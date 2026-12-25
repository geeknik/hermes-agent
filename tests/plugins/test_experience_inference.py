"""Public hook and CLI contracts for inference measurements and paired trials."""

import argparse
import json
from types import SimpleNamespace

import pytest

from hermes_constants import get_hermes_home
from plugins.experience_ledger import ledger, register


@pytest.fixture
def client(capsys, monkeypatch):
    hooks, cli = {}, {}
    register(SimpleNamespace(register_hook=hooks.__setitem__, register_cli_command=cli.update))
    parser = argparse.ArgumentParser()
    cli["setup_fn"](parser)
    monkeypatch.setattr(ledger.sys.stdin, "isatty", lambda: True)

    def invoke(*args):
        cli["handler_fn"](parser.parse_args(list(map(str, args))))
        return json.loads(capsys.readouterr().out)

    def observe(*responses, failed=False, checks=()):
        hooks["pre_llm_call"](turn_id="private-turn")
        hooks["post_tool_call"](turn_id="private-turn", tool_name="read_file", status="success")
        for command, stages in checks:
            hooks["post_tool_call"](turn_id="private-turn", tool_name="terminal", status="ok",
                                    args={"command": command}, result={"exit_code": 0, "pipeline_status": stages})
        for response in responses:
            hooks["post_api_request"](turn_id="private-turn", model="private-model", **response)
        hooks["on_session_end"](turn_id="private-turn", completed=not failed, failed=failed)
        return invoke("observations")[0]["id"]

    return invoke, observe


def response(tokens, duration, cached=0):
    return {"api_duration": duration, "started_at": 100, "first_chunk_at": 100.125,
            "usage": {"total_tokens": tokens, "prompt_tokens": tokens - 10, "cache_read_tokens": cached}}


def test_weighted_inference_and_review_cost(client):
    invoke, observe = client
    good = observe(response(110, 1, 75), response(210, 2))
    bad = observe(response(80, 0.5, 0))
    invoke("review", good, "verified")
    invoke("review", bad, "rejected")
    report = invoke("weekly")
    stats = report["current"]["inference"]
    assert stats["cache_read_fraction"] == pytest.approx(75 / 370)
    assert stats["mean_response_ms"] == pytest.approx(3500 / 3)
    assert stats["mean_first_chunk_ms"] == 125
    assert stats["tokens_per_verified_task"] == 400
    assert report["previous"]["inference"]["mean_response_ms"] is None
    assert invoke("observations", "--id", good)[0]["api_ms"] == 3000
    assert "private-" not in json.dumps(report)
    invoke("review", good, "unrated")
    assert invoke("weekly")["current"]["inference"]["tokens_per_verified_task"] is None


def test_missing_data_and_legacy_retention(client):
    invoke, observe = client
    number = observe(response(60, 1), response(20, float("nan"), 11), {"usage": None})
    invoke("review", number, "verified")
    stats = invoke("weekly")["current"]["inference"]
    assert stats["responses"] == 3 and stats["timed_responses"] == stats["cache_samples"] == 1
    assert stats["tokens_per_verified_task"] is None
    with ledger.database(get_hermes_home()) as conn:
        conn.execute("DELETE FROM turns")
        assert not conn.execute("SELECT 1 FROM inference_turns").fetchone()
        conn.execute("DROP TABLE inference_turns")
    assert invoke("weekly")["current"]["inference"]["cache_read_fraction"] is None


PIPE = ("pytest -q | tail", [0, 0])


def test_pipeline_outcomes_separate_evidence_grades_and_reviews(client):
    invoke, observe = client
    older = observe()
    with ledger.database(get_hermes_home()) as conn:
        conn.execute("UPDATE turns SET recorded = recorded - 691200 WHERE id = ?", (older,))
        conn.execute("DROP TABLE IF EXISTS check_sources")
    good = observe(checks=[PIPE])
    bad = observe(checks=[("pytest | tail", [1, 0])])
    observe(checks=[PIPE, ("pytest", None)])
    observe(checks=[PIPE, ("echo done", None)])
    observe(checks=[PIPE, ("pytest | tail", [1, 0])])
    observe(checks=[("pytest | tail", [0, 1])])
    observe(checks=[("pytest --collect-only | tail", [0, 0])])
    observe(checks=[PIPE], failed=True)
    weekly = invoke("weekly")
    assert weekly["previous"]["check_outcomes"]["unknown"] == 1
    groups = weekly["current"]["check_outcomes"]
    assert groups["unknown"] == 0 and groups["without_pipeline"]["completed"] == 2
    piped = groups["with_pipeline"]
    assert piped["completed"] == 5 and piped["verified_rate"] is None
    assert piped["final_grades"] == {"pipeline": 2, "direct": 1}
    assert piped["ungraded_reasons"] == {"mixed_exits": 1, "later_tool": 1}
    invoke("review", good, "needs_correction")
    invoke("review", bad, "verified")
    measured = invoke("weekly")["current"]["check_outcomes"]["with_pipeline"]
    assert measured["reviewed"] == 2 and measured["verified_rate"] == 0.5
    assert measured["needs_correction"] == measured["verified"] == 1
    invoke("review", bad, "unrated")
    assert invoke("weekly")["current"]["check_outcomes"]["with_pipeline"]["verified_rate"] == 0
    with ledger.database(get_hermes_home()) as conn:
        conn.execute("DELETE FROM turns")
        assert not conn.execute("SELECT 1 FROM check_sources").fetchone()


def test_paired_gate_rejects_individual_regressions(client):
    invoke, observe = client
    args = ["benchmark", "--matched"]
    pairs = []
    for i in range(10):
        a = observe(response(100, 2), checks=[PIPE] if i in (2, 3) else [])
        b = observe(response(90, 1), checks=[PIPE] if i in (0, 1, 2, 4) else [])
        pairs.append((a, b))
        for number in (a, b):
            invoke("review", number, "verified")
        args.extend(["--pair", i % 2 + 1, i + 1, a, b])
    passed = invoke(*args)
    assert passed["state"] == "passed"
    assert passed["candidate"]["cache_samples"] == 10
    reverse = ["benchmark", "--matched"]
    for i, (a, b) in enumerate(pairs):
        reverse.extend(["--pair", i % 2 + 1, i + 1, b, a])
    assert {"token_increase", "latency_increase"} <= set(invoke(*reverse)["reasons"])
    with pytest.raises(SystemExit):
        invoke(*args[:-5])
    with pytest.raises(SystemExit):
        invoke(*args[:-5], "--pair", 1, 1, *pairs[-1])
    missing = observe({"usage": {"total_tokens": 100}})
    invoke("review", missing, "verified")
    with pytest.raises(SystemExit):
        invoke(*args[:-1], missing)
    invoke("review", pairs[0][1], "needs_correction")
    invoke("review", pairs[1][0], "rejected")
    with ledger.database(get_hermes_home()) as conn:
        conn.execute("DELETE FROM check_sources WHERE turn_id = ?", (pairs[4][0],))
    result = invoke(*args)
    assert result["state"] == "rejected"
    assert result["regressions"] == 1 and "correctness_regression" in result["reasons"]
    changes = result["pipeline_pairs"]
    assert changes["candidate_only"] == {"gains": 1, "regressions": 1, "both_verified": 0, "neither_verified": 0}
    assert [changes[key]["both_verified"] for key in ("baseline_only", "both", "neither", "unknown")] == [1, 1, 5, 1]
    with pytest.raises(SystemExit):
        invoke(*args, "--pair", 1, 11, *pairs[0])
    invoke("review", pairs[0][1], "unrated")
    with pytest.raises(SystemExit):
        invoke(*args)
