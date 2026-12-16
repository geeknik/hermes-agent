"""Exercise the profile-local experiment lifecycle through the plugin CLI."""

import argparse
import json
import sys
from collections import Counter

import pytest

from hermes_constants import get_hermes_home
from plugins.experience_ledger import Turn
from plugins.experience_ledger.hypotheses import record_replay
from plugins.experience_ledger.ledger import database, record, run_command, setup_parser


@pytest.fixture
def improve(capsys, monkeypatch):
    parser = argparse.ArgumentParser()
    setup_parser(parser)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)

    def invoke(*args):
        run_command(parser.parse_args(args))
        return json.loads(capsys.readouterr().out)

    return invoke


def seed():
    for group in ("a", "a", "b"):
        record(get_hermes_home(), Turn(group, reads=3, repeats=2), "completed", 10)


def report(improve, key, **changes):
    counts = dict(pairs=10, projects=2, baseline_hits=5, candidate_hits=4,
                  regressions=0, baseline_tokens=1000, candidate_tokens=1000)
    args = []
    for name, value in (counts | changes).items():
        args.extend(["--" + name.replace("_", "-"), str(value)])
    return improve("result", key, *args)


def test_rejection_survives_observation_expiry_and_recurrence(improve):
    assert not improve("hypotheses")["pending"]
    seed()
    plan, = improve("hypotheses")["pending"]
    key = plan["id"]
    seed()
    assert improve("hypotheses")["pending"] == [plan]
    result = report(improve, key, candidate_hits=0, regressions=1, candidate_tokens=800)
    assert result["result"]["reasons"] == ["correctness_regression"]
    with database(get_hermes_home()) as conn:
        conn.execute("UPDATE turns SET recorded = 0")
    assert not improve("patterns")["findings"]
    seed()
    assert improve("hypotheses") == {
        "created": [], "pending": [],
        "suppressed": [{"id": key, "signal": "repeated_reads", "state": "rejected"}],
    }
    with pytest.raises(SystemExit, match="already evaluated"):
        report(improve, key)
    entry, = improve("history")["hypotheses"]
    assert entry["result"] == result["result"]
    assert entry["evidence"] == {"affected_turns": 3, "eligible_turns": 3, "affected_session_groups": 2}


@pytest.mark.parametrize(("changes", "reasons"), [
    ({}, []),
    ({"candidate_tokens": 1001}, ["token_increase"]),
    ({"baseline_hits": 6, "candidate_hits": 5}, ["insufficient_reduction"]),
    ({"baseline_hits": 0, "candidate_hits": 0}, ["no_baseline_signal"]),
])
def test_paired_thresholds(improve, changes, reasons):
    seed()
    key, = improve("hypotheses")["created"]
    result = report(improve, key, **changes)
    assert result["state"] == ("rejected" if reasons else "passed")
    assert result["result"]["reasons"] == reasons


def test_incomplete_or_invalid_report_leaves_plan_open(improve, monkeypatch):
    seed()
    key, = improve("hypotheses")["created"]
    for changes in ({"projects": 1}, {"pairs": 9}, {"baseline_hits": 11}, {"candidate_tokens": -1}):
        with pytest.raises(SystemExit, match="Invalid|Insufficient"):
            report(improve, key, **changes)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    with pytest.raises(SystemExit, match="interactive"):
        report(improve, key)
    assert improve("history")["hypotheses"][0]["state"] == "proposed"


def test_priorities_select_one_plan_then_skip_finished_and_expired_signals(improve):
    home = get_hermes_home()
    assert improve("priorities")["next_signal"] is None
    for group in ("a", "b", "a", "b"):
        record(home, Turn(group, errors=2, failures=Counter(arguments=2)), "completed", 100)
    for group in ("a", "b", "a"):
        record(home, Turn(group, command_failures=2, failures=Counter(prerequisite=2)), "completed", 10)
    assert improve("priorities")["next_signal"] == "multiple_tool_errors"
    improve("review", "5", "needs_correction")
    queue = improve("priorities")
    assert queue["next_signal"] == "multiple_nonzero_exits"
    assert queue["ranked"][0]["adverse_turns"] == 1
    assert not improve("history")["hypotheses"]
    plan, = improve("hypotheses", "--top")["pending"]
    assert plan["plan"]["signal"] == queue["next_signal"]
    assert improve("hypotheses", "--top")["pending"] == [plan]
    assert len(improve("history")["hypotheses"]) == 1
    report(improve, plan["id"], regressions=1)
    queue = improve("priorities")
    assert queue["deferred"][0]["reasons"] == ["trial_finished"]
    assert queue["next_signal"] == "multiple_tool_errors"
    with database(home) as conn:
        conn.execute("UPDATE turns SET recorded = 0 WHERE id <= 4")
    assert not improve("hypotheses", "--top")["pending"]


def test_priorities_use_one_cost_measure_and_count_distinct_adverse_turns(improve):
    home = get_hermes_home()
    for group in ("a", "b", "a"):
        record(home, Turn(group, errors=2, failures=Counter(arguments=2), requests=1, metered=1, tokens=200), "completed", 10)
        record(home, Turn(group, command_failures=2, failures=Counter(prerequisite=2), requests=1, metered=1, tokens=50), "completed", 90)
    queue = improve("priorities")
    assert queue["next_signal"] == "multiple_tool_errors"
    assert queue["ranked"][0]["affected_tokens"] == 600
    with database(home) as conn:
        conn.execute("UPDATE turns SET requests = 2 WHERE id = 2")
    queue = improve("priorities")
    assert queue["order_descending"][-1] == "affected_elapsed_ms"
    assert queue["next_signal"] == "multiple_nonzero_exits"
    assert queue["ranked"][0]["affected_tokens"] is None
    assert queue["ranked"][0]["fully_metered_turns"] == 2
    with database(home) as conn:
        conn.execute("UPDATE turns SET state = 'failed' WHERE id = 1")
    improve("review", "1", "rejected")
    assert improve("priorities")["ranked"][0]["adverse_turns"] == 1


def test_read_priority_needs_observed_benefit_and_clean_comparisons(improve):
    seed()
    assert improve("priorities")["deferred"][0]["reasons"] == ["no_observed_reduction"]
    for last in ("a", "b"):
        turn = Turn("c")
        for text in ("a", "a", last):
            turn.requests += 1
            turn.tool("read_file", {"path": "sample"}, "ok", json.dumps({"content": text}), 1)
        record(get_hermes_home(), turn, "completed", 10)
        queue = improve("priorities")
        if last == "a":
            assert queue["next_signal"] == "repeated_reads"
        else:
            assert queue["next_signal"] is None
            assert queue["deferred"][0]["reasons"] == ["review_read_risks"]


def test_rejected_synthetic_replay_removes_status_recommendation(improve):
    home = get_hermes_home()
    for group in ("a", "b", "c"):
        turn = Turn(group)
        for _ in range(3):
            turn.requests += 1
            turn.tool("read_file", {"path": "example"}, "ok", '{"content":"same"}', 1)
        record(home, turn, "completed", 20)
    assert improve("status")["next_signal"] == "repeated_reads"
    key, = improve("hypotheses", "--top")["created"]
    with database(home) as conn:
        record_replay(conn, key, {"state": "rejected"})
    assert improve("status")["next_signal"] is None
    assert improve("priorities")["deferred"][0]["reasons"] == ["synthetic_replay_rejected"]
    assert not improve("hypotheses", "--top")["pending"]
    assert improve("history")["hypotheses"][0]["state"] == "proposed"
