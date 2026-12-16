"""Behavior of bounded, content-free evidence collected by the observer."""

import json
import time
from types import SimpleNamespace

from hermes_constants import get_hermes_home
from plugins.experience_ledger import Turn, ledger
from plugins.experience_ledger.ledger import database, patterns, record


def test_distinct_causes_survive_without_tool_payloads():
    home = get_hermes_home()
    turn = Turn("group")
    for name, result in [
        ("terminal", {"exit_code": -1, "output": "Blocked: requires approval in unattended mode"}),
        ("write_file", {"stale_write_blocked": True}),
        ("patch", {"error": "patch is missing required arguments: private-value"}),
        ("terminal", {"exit_code": 124, "output": "Timed out"}),
        ("terminal", {"exit_code": 1, "output": "private-value"}),
        ("terminal", {"exit_code": 2, "output": "No such file or directory"}),
        ("terminal", "malformed private-value"),
    ]:
        turn.tool(name, {}, "error", json.dumps(result), 1)
    record(home, turn, "completed", 1)
    report = patterns(home)
    assert report["error_causes"] == dict(approval=1, stale_write=1, arguments=1, timeout=1,
                                          execution=1, prerequisite=1, unknown=1)
    with database(home) as conn:
        assert "private-value" not in "\n".join(conn.iterdump())
        conn.execute("DELETE FROM turns")
    assert not any(patterns(home)["error_causes"].values())


def test_only_specific_repeated_causes_can_seed_recovery_plans():
    home = get_hermes_home()
    for group in "aab":
        turn = Turn(group)
        for _ in range(2):
            turn.tool("terminal", {}, "error", {"exit_code": -1, "output": "Blocked: approval required"}, 1)
            turn.tool("write_file", {}, "error", {"stale_write_blocked": True}, 1)
        record(home, turn, "completed", 1)
    assert {item["signal"] for item in patterns(home)["findings"]} == {"approval_required", "stale_write"}


def test_revision_comparison_excludes_other_skills_and_straddling_turns(monkeypatch):
    home = get_hermes_home()
    stamp = int(time.time()) - 100
    monkeypatch.setattr(ledger, "time", SimpleNamespace(time=lambda: stamp))
    for step in range(6):
        stamp += 1
        if step == 2:
            ledger.observe_skill("patched", "private-skill")
        turn = Turn("group")
        skill = "other" if step == 4 else "private-skill"
        for _ in range(2):
            turn.tool("skill_view", {}, "ok", {"success": True, "name": skill}, 1)
        turn.tool("terminal", {}, "error", {"exit_code": 1}, 1)
        record(home, turn, "interrupted" if step == 5 else "completed", 1000 if step == 3 else 0)
    ledger.rate(home, 1, "verified")
    report = ledger._weekly(home, SimpleNamespace(skill="private-skill"))["revision"]
    assert report["before"]["turns"] == 2
    assert report["before"]["verified"] == 1
    assert report["before"]["error_causes"] == {"execution": 2}
    assert report["after"]["turns"] == 0
    assert report["after"]["tool_error_rate"] is None
    stamp += 1
    record(home, turn, "completed", 0)
    after = ledger._weekly(home, SimpleNamespace(skill="private-skill"))["revision"]["after"]
    assert after["turns"] == 1 and after["tool_error_rate"] == 0.3333
    with database(home) as conn:
        assert "private-skill" not in "\n".join(conn.iterdump())
