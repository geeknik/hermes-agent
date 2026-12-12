"""Exercise the profile-local experiment lifecycle through the plugin CLI."""

import argparse
import json
import sys

import pytest

from hermes_constants import get_hermes_home
from plugins.experience_ledger import Turn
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
