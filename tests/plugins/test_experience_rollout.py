"""Operator promotion and automatic rollback via registered CLI and observer hooks."""

import argparse
import json
import sys
from dataclasses import asdict
from types import SimpleNamespace

import pytest

from hermes_constants import get_hermes_home
from plugins.experience_ledger import Turn, register
from plugins.experience_ledger.hypotheses import Trial, evaluate, record_replay
from plugins.experience_ledger.ledger import database, record


@pytest.fixture
def pilot(monkeypatch, capsys):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    cli, hooks = {}, {}
    register(SimpleNamespace(register_hook=hooks.__setitem__, register_cli_command=cli.update))
    parser = argparse.ArgumentParser()
    cli["setup_fn"](parser)

    def invoke(*args):
        cli["handler_fn"](parser.parse_args(args))
        return json.loads(capsys.readouterr().out)

    for group in "aab":
        record(get_hermes_home(), Turn(group, errors=2), "completed", 10)
    key, = invoke("hypotheses")["created"]
    return invoke, hooks, key


def evidence(key, synthetic=True, real=True):
    trial = Trial(10, 2, 5, 4, 0, 100, 90)
    with database(get_hermes_home()) as conn:
        if synthetic:
            record_replay(conn, key, {
                "source": "synthetic", "suite": "tool-recovery-v1", "state": "passed",
                "counts": asdict(trial), "reasons": [], "baseline_correct": 9, "candidate_correct": 9,
            })
        if real:
            evaluate(conn, key, trial)


def begin(hooks, turn, **changes):
    args = dict(turn_id=turn, session_id=turn, platform="cli", is_first_turn=True, user_message="Refactor app.py")
    return hooks["pre_llm_call"](**(args | changes))


def finish(hooks, turn, errors=False, failed=False):
    for _ in range(2):
        hooks["post_tool_call"](turn_id=turn, tool_name="patch", status="error" if errors else "ok")
    hooks["on_session_end"](turn_id=turn, completed=not failed, failed=failed)


@pytest.mark.parametrize("synthetic", [True, False])
def test_both_trials_required(pilot, synthetic):
    invoke, hooks, key = pilot
    evidence(key, synthetic=synthetic, real=not synthetic)
    with pytest.raises(SystemExit, match="passing"):
        invoke("promote", key)
    assert begin(hooks, "inactive") is None


def test_profile_scope_first_turn_and_manual_stop(pilot, monkeypatch, tmp_path):
    invoke, hooks, key = pilot
    evidence(key)
    assert begin(hooks, "before") is None
    with monkeypatch.context() as patch:
        patch.setattr(sys.stdin, "isatty", lambda: False)
        with pytest.raises(SystemExit, match="interactive"):
            invoke("promote", key)
    invoke("promote", key)
    assert begin(hooks, "chat", user_message="Hello") is None
    assert begin(hooks, "gateway", platform="telegram") is None
    assert begin(hooks, "child", parent_session_id="owner") is None
    assert begin(hooks, "continued", is_first_turn=False) is None
    with monkeypatch.context() as patch:
        patch.setenv("HERMES_HOME", str(tmp_path / "other"))
        assert begin(hooks, "other") is None
    assert "argument schema" in begin(hooks, "first")["context"]
    assert begin(hooks, "first") is None
    finish(hooks, "first")
    invoke("review", "1", "rejected")
    active, = invoke("rollouts")["rollouts"]
    assert active["retained_turns"] == 1
    assert active["latest_observation_id"] == 4
    assert active["stopped"] is None
    with pytest.raises(SystemExit, match="matching"):
        invoke("rollback", "wrong")
    invoke("rollback", key)
    assert begin(hooks, "stopped") is None
    with pytest.raises(SystemExit, match="retired"):
        invoke("promote", key)


@pytest.mark.parametrize("reason", ["failed_turn", "needs_correction", "rejected", "above_baseline"])
def test_automatic_stop_only_for_exposed_turns(pilot, reason):
    invoke, hooks, key = pilot
    evidence(key)
    invoke("promote", key)
    if reason == "above_baseline":
        for i in range(11):
            assert begin(hooks, str(i))
            finish(hooks, str(i), errors=i >= 5)
    else:
        assert begin(hooks, "first")
        finish(hooks, "first", failed=reason == "failed_turn")
        if reason != "failed_turn":
            invoke("review", "4", reason)
    assert invoke("rollouts")["rollouts"][0]["reason"] == reason
    assert begin(hooks, "next") is None


@pytest.mark.parametrize("reason", ["invalid_evidence", "expired"])
def test_stale_or_modified_evidence_disables_delivery(pilot, reason):
    invoke, hooks, key = pilot
    evidence(key)
    invoke("promote", key)
    with database(get_hermes_home()) as conn:
        if reason == "expired":
            conn.execute("UPDATE rollouts SET started = started - 2592000")
        else:
            conn.execute("UPDATE hypotheses SET plan = ?", (json.dumps({"intervention": "unapproved"}),))
    assert begin(hooks, "next") is None
    assert invoke("rollouts")["rollouts"][0]["reason"] == reason
