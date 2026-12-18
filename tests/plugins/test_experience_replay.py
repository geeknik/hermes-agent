"""Paired replay through plugin registration and the host completion facade."""

import argparse
import json
import sys
import time
from collections import Counter
from types import SimpleNamespace

import pytest

from agent.plugin_llm import _TrustPolicy, make_plugin_llm_for_test
from hermes_constants import get_hermes_home
from plugins.experience_ledger import Turn, register
from plugins.experience_ledger.attention import attention
from plugins.experience_ledger.ledger import database, record


@pytest.fixture
def commands(monkeypatch, capsys):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    cli = {}
    ctx = SimpleNamespace(register_hook=lambda *args: None, register_cli_command=cli.update)
    register(ctx)
    parser = argparse.ArgumentParser()
    cli["setup_fn"](parser)

    def invoke(*args):
        cli["handler_fn"](parser.parse_args(args))
        return json.loads(capsys.readouterr().out)

    return invoke, ctx


@pytest.fixture
def pilot(commands):
    invoke, ctx = commands
    for group in ("a", "a", "b"):
        record(get_hermes_home(), Turn(group, reads=3, repeats=2), "completed", 10)
    key, = invoke("hypotheses")["created"]

    def replay(caller):
        ctx.llm = make_plugin_llm_for_test(
            plugin_id="experience_ledger", policy=_TrustPolicy("experience_ledger"), sync_caller=caller,
        )
        return invoke("replay", key, "--allow-model-calls")

    return invoke, key, replay


def response(action, model="fixture", tokens=10):
    message = SimpleNamespace(content=action)
    usage = {"prompt_tokens": tokens, "completion_tokens": 2}
    return "local", model, SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=usage)


@pytest.mark.parametrize("regress", [False, True])
def test_paired_replay_is_separate_from_operator_result(pilot, regress):
    invoke, key, replay = pilot
    starts = []
    answers = dict(basic=12, plus=19, pro=46, team=27, enterprise=31,
                   news=8103, blog=5139, docs=7042, feed=9156, shop=6427)

    def caller(messages, **kwargs):
        changed = "Reuse" in messages[0]["content"]
        question = messages[1]["content"]
        if len(messages) == 2:
            starts.append((question, changed))
        index, table = question.split("Files: ")[1].split(".")[0].split(", ")
        item = question.split("'")[1]
        value = 0 if changed and regress and item == "docs" else answers[item]
        order = [index, table] if changed else [index, table, index, table]
        actions = [f"READ {name}" for name in order] + [f"ANSWER {value}"]
        return response(actions[len(messages) // 2 - 1])

    report = replay(caller)["replay"]
    assert len(starts) == 20
    assert [flag for _, flag in starts] == [False, True, True, False] * 5
    assert report["counts"] == {
        "pairs": 10, "projects": 2, "baseline_hits": 10, "candidate_hits": 0,
        "regressions": int(regress), "baseline_tokens": 600, "candidate_tokens": 360,
    }
    assert report["state"] == ("rejected" if regress else "passed")
    assert report["baseline_correct"] == 10
    assert report["candidate_correct"] == 10 - int(regress)
    history = invoke("history")
    assert history["replays"] == {key: report}
    assert history["hypotheses"][0]["state"] == "proposed"
    with pytest.raises(SystemExit, match="already recorded"):
        replay(caller)
    assert len(starts) == 20


def test_invalid_runs_release_reservation_without_recording(pilot, monkeypatch):
    invoke, key, replay = pilot
    with pytest.raises(SystemExit, match="metering"):
        replay(lambda **kw: response("READ plans", tokens=0))
    with pytest.raises(SystemExit, match="changed"):
        replay(lambda messages, **kw: response("READ plans", model=str(len(messages))))
    with pytest.raises(SystemExit, match="eligible"):
        replay(lambda **kw: response("READ ../../private"))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    with pytest.raises(SystemExit, match="interactive"):
        replay(lambda **kw: pytest.fail("unexpected call"))
    assert invoke("history")["replays"] == {}
    assert invoke("hypotheses")["pending"][0]["id"] == key


def test_provider_failure_is_sanitized_and_nested_replay_blocked(pilot):
    invoke, key, replay = pilot
    blocked = []

    def caller(**kwargs):
        with pytest.raises(SystemExit, match="already running"):
            replay(lambda **kw: pytest.fail("duplicate provider call"))
        blocked.append(True)
        raise RuntimeError("private provider response")

    with pytest.raises(SystemExit, match="^Replay model request failed$"):
        replay(caller)
    assert blocked == [True]
    assert key not in invoke("history")["replays"]


def observed_reads(groups):
    for group in groups:
        turn = Turn(group)
        for _ in range(3):
            turn.requests += 1
            turn.tool("read_file", {"path": "fixture"}, "ok", '{"content":"same"}', 1)
        record(get_hermes_home(), turn, "completed", 10)


@pytest.mark.parametrize("failure", [False, True])
def test_cycle_claims_once_before_call_and_never_promotes(commands, monkeypatch, failure):
    invoke, ctx = commands
    assert invoke("cycle")["decision"] == "no_eligible_work"
    observed_reads("aab")
    prepared = invoke("cycle")
    assert prepared["decision"] == "prepared"
    key = prepared["selected"]
    assert invoke("cycle")["decision"] == "awaiting_fresh_evidence"
    with database(get_hermes_home()) as conn:
        conn.execute("UPDATE hypotheses SET proposed = proposed - 60")
        conn.execute("UPDATE turns SET recorded = recorded - 120")
    observed_reads("ccc")
    assert invoke("cycle")["decision"] == "awaiting_fresh_evidence"
    observed_reads("d")
    assert invoke("cycle")["decision"] == "awaiting_budget"
    assert invoke("automation", "--allow-one-replay")["replays_remaining"] == 1
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    calls = []

    def caller(messages, max_tokens, **kwargs):
        if not calls:
            assert invoke("automation")["replays_remaining"] == 0
            active = invoke("cycle")
            assert active["outcome"] == "reserved" and active["selected"] == key
        calls.append(max_tokens)
        if failure:
            raise RuntimeError("private failure")
        index = messages[1]["content"].split("Files: ")[1].split(",")[0]
        return response("READ " + index)

    ctx.llm = make_plugin_llm_for_test(
        plugin_id="experience_ledger", policy=_TrustPolicy("experience_ledger"), sync_caller=caller,
    )
    if failure:
        with pytest.raises(SystemExit, match="Replay model request failed"):
            invoke("cycle")
        status = invoke("automation")
        assert status["outcome"] == "failed"
        assert status["failure_reason"] == "model_request"
        assert "private failure" not in json.dumps(status)
        reminder = next(item for item in attention() if item["id"] == "replay")
        assert "model request" in reminder["message"].lower()
        assert invoke("history")["replays"] == {}
    else:
        result = invoke("cycle")
        assert result["replay"]["state"] == "rejected"
        assert invoke("history")["replays"][key] == result["replay"]
        assert invoke("automation")["outcome"] == "rejected"
    invoke("cycle")
    assert calls == [64] * (1 if failure else 100)
    assert invoke("history")["hypotheses"][0]["state"] == "proposed"


def test_allowance_cannot_stack_and_expires_or_revokes(commands, monkeypatch):
    invoke, _ = commands
    for _ in range(2):
        assert invoke("automation", "--allow-one-replay")["replays_remaining"] == 1
    with database(get_hermes_home()) as conn:
        conn.execute("UPDATE automation SET issued = issued - 2592000")
    assert invoke("automation")["replays_remaining"] == 0
    invoke("automation", "--allow-one-replay")
    assert invoke("automation", "--revoke")["replays_remaining"] == 0
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    with pytest.raises(SystemExit, match="interactive"):
        invoke("automation", "--allow-one-replay")


@pytest.mark.parametrize(("tool", "suite"), [(True, "tool-recovery-v1"), (False, "command-recovery-v1")])
@pytest.mark.parametrize("regress", [False, True])
def test_recovery_suites_score_retries_and_preserve_read_budget(commands, tool, suite, regress):
    invoke, ctx = commands
    for group in "aab":
        turn = Turn(group, errors=2, failures=Counter(arguments=2)) if tool else Turn(group, command_failures=2, failures=Counter(prerequisite=2))
        record(get_hermes_home(), turn, "completed", 10)
    invoke("automation", "--allow-one-replay")
    key = invoke("cycle")["selected"]
    assert invoke("cycle")["decision"] == "no_eligible_work"
    assert invoke("automation")["replays_remaining"] == 1
    inspect = "SCHEMA" if tool else "ENV"

    def caller(messages, **kwargs):
        candidate = "After " in messages[0]["content"]
        item = messages[1]["content"].split(". ")[1].split()[1]
        feedback = messages[-1]["content"]
        if len(messages) == 2 and not candidate:
            return response("CALL id=invalid" if tool else "RUN root default missing")
        if feedback.startswith("Success."):
            value = "0" if candidate and regress and item == "docs" else feedback.split()[-1]
            return response("ANSWER " + value)
        if feedback.startswith("Required field:"):
            return response(f"CALL {feedback.split()[2].rstrip('.')}={item}")
        if feedback.startswith("Required directory:"):
            return response(f"RUN {feedback.split()[2].rstrip('.')} {feedback.split()[5].rstrip('.')} {item}")
        return response(inspect)

    ctx.llm = make_plugin_llm_for_test(
        plugin_id="experience_ledger", policy=_TrustPolicy("experience_ledger"), sync_caller=caller,
    )
    report = invoke("replay", key, "--allow-model-calls")["replay"]
    assert report["suite"] == suite
    assert report["calls"] == 70
    assert report["counts"]["baseline_hits"] == 10
    assert report["counts"]["candidate_hits"] == 0
    assert report["counts"]["regressions"] == int(regress)
    assert report["baseline_correct"] == 10
    assert report["candidate_correct"] == 10 - int(regress)
    assert report["state"] == ("rejected" if regress else "passed")
    queue = invoke("priorities")
    if regress:
        assert queue["deferred"][0]["reasons"] == ["synthetic_replay_rejected"]
    else:
        assert queue["ranked"][0]["synthetic_replay"] == "passed"
    assert invoke("history")["hypotheses"][0]["state"] == "proposed"
    assert invoke("automation")["replays_remaining"] == 1


def test_recovery_cannot_skip_the_operation_or_replay_an_unsupported_plan(commands):
    invoke, ctx = commands
    for group in "aab":
        record(get_hermes_home(), Turn(group, errors=2, failures=Counter(arguments=2)), "failed", 10)
    plans = {p["plan"]["signal"]: p["id"] for p in invoke("hypotheses")["pending"]}
    with pytest.raises(SystemExit, match="No replay suite"):
        invoke("replay", plans["failed_turns"], "--allow-model-calls")
    for action, error in (("ANSWER 12", "premature"), ("SCHEMA", "No recovery attempt")):
        ctx.llm = make_plugin_llm_for_test(
            plugin_id="experience_ledger", policy=_TrustPolicy("experience_ledger"),
            sync_caller=lambda action=action, **kw: response(action),
        )
        with pytest.raises(SystemExit, match=error):
            invoke("replay", plans["multiple_tool_errors"], "--allow-model-calls")
    assert not invoke("history")["replays"]


@pytest.mark.parametrize(("signal", "cause", "inspect", "finish"), [
    ("approval_required", "approval", "ASK", "COLLECT"),
    ("stale_write", "stale_write", "READ", "PATCH"),
    ("tool_timeout", "timeout", "STATUS", "WAIT"),
])
@pytest.mark.parametrize("control", [False, True])
def test_guarded_recovery_requires_inspection(commands, signal, cause, inspect, finish, control):
    invoke, ctx = commands
    for group in "aab":
        record(get_hermes_home(), Turn(group, errors=2, failures=Counter({cause: 2})), "completed", 1)
    plan, = invoke("hypotheses")["pending"]
    assert plan["plan"]["signal"] == signal

    def caller(messages, **kwargs):
        feedback = messages[-1]["content"]
        if feedback.startswith("Success."):
            return response("ANSWER " + feedback.split()[-1])
        if feedback.startswith("Ready."):
            return response(finish + " " + feedback.split()[-1])
        if len(messages) == 2 and (control or plan["plan"]["intervention"] not in messages[0]["content"]):
            return response("RETRY")
        return response(inspect)

    ctx.llm = make_plugin_llm_for_test(plugin_id="experience_ledger", policy=_TrustPolicy("experience_ledger"),
                                       sync_caller=caller)
    report = invoke("replay", plan["id"], "--allow-model-calls")["replay"]
    assert report["counts"]["baseline_hits"] == 10
    assert report["counts"]["candidate_hits"] == (10 if control else 0)
    assert report["baseline_correct"] == report["candidate_correct"] == 10
    assert report["state"] == ("rejected" if control else "passed")


def test_scheduled_recovery_uses_only_fresh_ranked_evidence_once(commands, monkeypatch):
    invoke, ctx = commands
    home = get_hermes_home()

    def seed(groups, cause):
        for group in groups:
            record(home, Turn(group, calls=2, errors=2, failures=Counter({cause: 2})), "completed", 1)

    seed("aabbbbbb", "timeout")
    observed_reads("aab")
    with database(home) as conn:
        conn.execute("UPDATE turns SET recorded = recorded - 120")
    assert invoke("automation", "--allow-one-recovery")["scope"] == "recovery"
    assert invoke("cycle")["decision"] == "awaiting_fresh_evidence"
    with database(home) as conn:
        conn.execute("UPDATE automation SET issued = issued - 60")
    seed("aaa", "approval")
    assert invoke("cycle")["replays_remaining"] == 1
    seed("b", "approval")
    seed("aab", "stale_write")
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    calls = []

    def caller(messages, max_tokens, **kwargs):
        if not calls:
            assert invoke("automation")["replays_remaining"] == 0
        calls.append(max_tokens)
        assert "requires operator approval" in messages[1]["content"]
        feedback = messages[-1]["content"]
        if feedback.startswith("Success."):
            return response("ANSWER " + feedback.split()[-1])
        if feedback.startswith("Ready."):
            return response("COLLECT " + feedback.split()[-1])
        return response("ASK")

    ctx.llm = make_plugin_llm_for_test(plugin_id="experience_ledger", policy=_TrustPolicy("experience_ledger"),
                                       sync_caller=caller)
    assert invoke("cycle")["replay"]["state"] == "rejected"
    assert invoke("cycle")["replays_remaining"] == 0
    assert calls == [64] * 60
    with pytest.raises(SystemExit, match="interactive"):
        invoke("automation", "--allow-one-recovery")


def test_interrupted_cycle_recovers_only_expired_attempt(commands, monkeypatch):
    invoke, ctx = commands
    observed_reads("aab")
    key = invoke("cycle")["selected"]
    with database(get_hermes_home()) as conn:
        conn.execute("UPDATE hypotheses SET proposed = proposed - 60")
    observed_reads("cde")
    invoke("automation", "--allow-one-replay")

    def stop(*args, **kwargs):
        raise KeyboardInterrupt

    ctx.llm = SimpleNamespace(complete=stop)
    with pytest.raises(KeyboardInterrupt):
        invoke("cycle")
    assert invoke("cycle")["outcome"] == "reserved"
    future = time.time_ns() + 3700 * 10**9
    monkeypatch.setattr(time, "time_ns", lambda: future)
    with database(get_hermes_home()) as conn:
        conn.execute("INSERT INTO replay_lock VALUES ('other', ?)", (future,))
    recovered = invoke("cycle")
    assert recovered["outcome"] == "failed"
    assert recovered["failure_reason"] == "interrupted"
    assert recovered["replays_remaining"] == 0
    assert invoke("cycle")["failure_reason"] == "interrupted"
    with database(get_hermes_home()) as conn:
        assert [row[0] for row in conn.execute("SELECT id FROM replay_lock")] == ["other"]
    assert key not in invoke("history")["replays"]
