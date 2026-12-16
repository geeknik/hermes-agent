"""Lean evidence through the registered terminal observer and CLI."""

import argparse
import json
import sys
import time
from types import SimpleNamespace

import pytest

from hermes_constants import get_hermes_home
from plugins.experience_ledger import ledger, register


@pytest.fixture
def observer(capsys):
    cli, hooks = {}, {}
    register(SimpleNamespace(register_hook=hooks.__setitem__, register_cli_command=cli.update))
    parser = argparse.ArgumentParser()
    cli["setup_fn"](parser)

    def invoke(*args):
        cli["handler_fn"](parser.parse_args(args))
        return json.loads(capsys.readouterr().out)

    def turn(*calls):
        hooks["pre_llm_call"](turn_id="test")
        for command, result, options in calls:
            hooks["post_tool_call"](turn_id="test", tool_name="terminal",
                                    args={"command": command, **options}, result=result, status="ok")
        hooks["on_session_end"](turn_id="test", completed=True)

    return invoke, turn


def test_lean_exits_are_separate_from_proof_and_axiom_evidence(observer, monkeypatch):
    invoke, turn = observer
    now = int(time.time())
    monkeypatch.setattr(ledger, "time", SimpleNamespace(time=lambda: now))
    turn(
        ("lake env lean Private.lean", json.dumps({"exit_code": 0, "output":
            "'secret' does not depend on any axioms\n'other' depends on axioms: [Classical.choice]"}), {}),
        ("lean -j1 ./Pending.lean", {"exit_code": 0, "output":
            "Pending.lean:3:8: warning: declaration uses `sorry`\n'pending' depends on axioms: [sorryAx]"}, {}),
        ("lean Failed.lean", {"exit_code": 1, "output": "'bad' does not depend on any axioms"}, {}),
        ("lake build My.Target", {"exit_code": 0, "output": "'cached' does not depend on any axioms"}, {}),
        ("lake build", {"exit_code": 1}, {}),
    )
    report = invoke("weekly")["current"]
    assert report["test_runs_zero_exit"] == report["test_runs_nonzero_exit"] == 0
    counts = report["lean"]
    assert (counts["checks_zero_exit"], counts["checks_nonzero_exit"]) == (2, 1)
    assert (counts["builds_zero_exit"], counts["builds_nonzero_exit"]) == (1, 1)
    assert counts["axiom_reports"] == 3
    assert counts["sorry_checks"] == 1
    assert counts["proof_completion_rate"] is None
    assert invoke("observations")[0]["proof"] == "unrated"
    db = get_hermes_home() / "experience-ledger" / "turns.sqlite3"
    assert all(marker not in db.read_bytes() for marker in (b"Private.lean", b"secret", b"Classical.choice"))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    with pytest.raises(SystemExit, match="interactive"):
        invoke("proof", "1", "complete")
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    invoke("proof", "1", "complete")
    assert invoke("weekly")["current"]["lean"]["proof_completion_rate"] == 1
    assert invoke("observations")[0]["verdict"] == "unrated"
    now += 7 * 86400
    invoke("proof", "1", "incomplete")
    report = invoke("weekly")
    assert report["current"]["lean"] is None
    assert report["previous"]["lean"]["proof_completion_rate"] == 0
    now += 24 * 86400
    with ledger.database(get_hermes_home()) as conn:
        assert conn.execute("SELECT count(*) FROM lean_turns").fetchone()[0] == 0


def test_ambiguous_and_background_commands_are_ineligible(observer, monkeypatch):
    invoke, turn = observer
    turn(
        ("lean P.lean | cat", {"exit_code": 0}, {}),
        ("lake build && true", {"exit_code": 0}, {}),
        ("lean --run Main.lean", {"exit_code": 0}, {}),
        ("lean --version", {"exit_code": 0}, {}),
        ("lake env lean P.lean", {"exit_code": 0}, {"background": True}),
        ("lake build", {"exit_code": 0, "session_id": "job"}, {}),
        ("lean P.lean", {"exit_code": False}, {}),
        ("echo lean P.lean", {"exit_code": 0}, {}),
    )
    assert invoke("weekly")["current"]["lean"] is None
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    with pytest.raises(SystemExit, match="Lean"):
        invoke("proof", "1", "complete")


def test_simple_lean_wrappers_preserve_only_attributable_exits(observer):
    invoke, turn = observer
    turn(
        ("cd ./project && lake env lean Main.lean 2>&1", {"exit_code": 0}, {}),
        ("lake build Main 2>&1", {"exit_code": 1}, {}),
        ("cd ./missing && lake build Main", {"exit_code": 1}, {}),
        ("cd $(echo bad) && lake build", {"exit_code": 0}, {}),
        ("cd project && lake env lean Main.lean 2>&1 | head -10; true", {"exit_code": 0}, {}),
    )
    counts = invoke("weekly")["current"]["lean"]
    assert (counts["checks_zero_exit"], counts["checks_nonzero_exit"]) == (1, 0)
    assert (counts["builds_zero_exit"], counts["builds_nonzero_exit"]) == (0, 1)
    assert (counts["checks_unknown_exit"], counts["builds_unknown_exit"]) == (0, 1)


def test_filtered_lean_pipelines_supply_no_exit_or_proof_evidence(observer, monkeypatch):
    invoke, turn = observer
    command = "cd project && lake env lean Main.lean 2>&1 | head -20"
    turn(
        (command, {"exit_code": 0, "output": "'cached' does not depend on any axioms"}, {}),
        ("cd ./project && lake build Main 2>&1 | tail -n 10", {"exit_code": 1}, {}),
        (command, {"exit_code": 0}, {"background": True}),
        (command, {"exit_code": 0, "session_id": "job"}, {}),
    )
    counts = invoke("weekly")["current"]["lean"]
    assert counts["checks_unknown_exit"] == counts["builds_unknown_exit"] == 1
    assert counts["checks_zero_exit"] == counts["checks_nonzero_exit"] == 0
    assert counts["builds_zero_exit"] == counts["builds_nonzero_exit"] == 0
    assert counts["axiom_reports"] == 0
    assert counts["proof_completion_rate"] is None
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    with pytest.raises(SystemExit, match="Lean"):
        invoke("proof", "1", "complete")
