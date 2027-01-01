"""Behavior of bounded, content-free evidence collected by the observer."""

import json
import time
from types import SimpleNamespace

from hermes_constants import get_hermes_home
from plugins.experience_ledger import Observer, Turn, ledger
from plugins.experience_ledger.ledger import database, patterns, record


def test_recovery_distinguishes_first_retry_from_later_success_and_counts_calls():
    home = get_hermes_home()
    observer = Observer()
    observer.begin(turn_id="private-turn")

    def terminal(request, command, timeout, code):
        observer.tool(turn_id="private-turn", tool_name="terminal", api_request_id=request,
                      args={"command": command, "timeout": timeout, "workdir": "/private-dir"},
                      status="error" if code else "ok",
                      result=json.dumps({"exit_code": code, "output": "Timed out" if code else "private-data"}))

    terminal("private-first", "private-command", 5, 124)
    terminal("private-first", "private-command", 5, 0)  # sibling, before the model saw the error
    terminal("private-next", "other", 5, 0)
    terminal("private-retry", "private-command", 10, 124)
    terminal("private-final", "private-command", 15, 0)
    observer.end(turn_id="private-turn", completed=True)
    weekly = ledger._weekly(home, SimpleNamespace(skill=None))
    current = weekly["current"]
    assert current["reviewed"] == current["verified"] == 0
    report = current["recovery"]
    assert report["tracked_turns"] == 1 and report["unmatched_turns"] == 0
    assert report["by_cause"]["timeout"]["changed_timeout"] == {
        "turns": 1, "first_successes": 0, "eventual_successes": 1, "mean_calls_to_success": 4,
    }
    with database(home) as conn:
        assert "private-" not in "\n".join(conn.iterdump())
        conn.execute("DELETE FROM turns")
        assert not conn.execute("SELECT 1 FROM tool_recovery").fetchone()


def test_recovery_requires_an_attributable_result_and_excludes_legacy_and_interrupted_turns():
    home = get_hermes_home()
    observer = Observer()
    for index, result in enumerate((
        {"exit_code": 0, "session_id": "job"}, {"exit_code": 0, "pipeline_status": [1, 0]},
        {"exit_code": False}, {"exit_code": 0, "cwd_fallback": "elsewhere"},
        {"exit_code": 0, "executed": False}, {"exit_code": 0}, {"exit_code": 0},
    )):
        observer.begin(turn_id="turn")
        for request, payload in (("first", {"exit_code": 1}), ("second", result)):
            observer.tool(turn_id="turn", tool_name="terminal", args={"command": "example"},
                          api_request_id=request, result=payload, status="error" if request == "first" else "ok")
        observer.end(turn_id="turn", completed=True, interrupted=index == 5)
    with database(home) as conn:
        conn.execute("DELETE FROM tool_recovery WHERE turn_id = 7")
    report = ledger._weekly(home, SimpleNamespace(skill=None))["current"]["recovery"]
    assert report["unmeasured_turns"] == 1 and report["tracked_turns"] == 5
    assert report["unmatched_turns"] == 0
    assert report["by_cause"]["execution"]["unchanged"] == {
        "turns": 5, "first_successes": 0, "eventual_successes": 0, "mean_calls_to_success": None,
    }


def test_recovery_requires_request_identity_and_distinguishes_intervening_work():
    observer = Observer()
    for request in ("", "first"):
        observer.begin(turn_id="turn")
        for batch, cwd, code in ((request, "/a", 1), ("second", "/b", 0), ("third", "/a", 0)):
            observer.tool(turn_id="turn", tool_name="terminal", api_request_id=batch,
                          args={"command": "example", "workdir": cwd}, status="error" if code else "ok",
                          result={"exit_code": code})
        observer.end(turn_id="turn", completed=True)
    report = ledger._weekly(get_hermes_home(), SimpleNamespace(skill=None))["current"]["recovery"]
    assert report["unsupported_turns"] == 1 and report["tracked_turns"] == 1
    assert report["by_cause"]["execution"]["after_other_calls"] == {
        "turns": 1, "first_successes": 1, "eventual_successes": 1, "mean_calls_to_success": 2,
    }


def test_stale_write_recovery_matches_the_path_and_requires_verified_bytes():
    home = get_hermes_home()
    observer = Observer()
    for path, verified in (("same", True), ("other", True), ("same", False)):
        observer.begin(turn_id="turn")
        observer.tool(turn_id="turn", tool_name="write_file", api_request_id="first", status="error",
                      args={"path": "same", "content": "old"}, result={"stale_write_blocked": True})
        observer.tool(turn_id="turn", tool_name="read_file", api_request_id="read", status="ok",
                      args={"path": "same"})
        observer.tool(turn_id="turn", tool_name="write_file", api_request_id="second", status="ok",
                      args={"path": path, "content": "new"}, result={"verified": verified, "bytes_written": 3})
        observer.end(turn_id="turn", completed=True)
    report = ledger._weekly(home, SimpleNamespace(skill=None))["current"]["recovery"]
    assert report["tracked_turns"] == 3 and report["unmatched_turns"] == 1
    assert report["by_cause"]["stale_write"]["changed_content"] == {
        "turns": 2, "first_successes": 1, "eventual_successes": 1, "mean_calls_to_success": 2,
    }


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


def test_weekly_recurrence_counts_turns_once_per_cause_and_separates_weeks(monkeypatch):
    home = get_hermes_home()
    stamp = int(time.time()) - 7 * 86400
    monkeypatch.setattr(ledger, "time", SimpleNamespace(time=lambda: stamp))

    def observe(group, timeouts, state):
        turn = Turn(group)
        for _ in range(timeouts):
            turn.tool("terminal", {}, "error", {"timed_out": True}, 1)
        turn.tool("write_file", {}, "error", {"stale_write_blocked": True}, 1)
        record(home, turn, state, 1)

    observe("previous", 1, "completed")
    stamp += 7 * 86400
    observe("same", 3, "completed")
    observe("same", 2, "failed")
    observe("other", 1, "completed")
    observe("ignored", 2, "interrupted")
    report = ledger._weekly(home, SimpleNamespace(skill=None))
    current = report["current"]["failure_recurrence"]
    assert current["error_turns"] == 3 and current["incomplete_turns"] == 0
    assert current["by_cause"]["timeout"] == {
        "affected_turns": 3, "repeated_turns": 2, "repeated_session_groups": 1,
        "additional_errors": 3, "repeat_rate": 0.6667,
    }
    assert current["by_cause"]["stale_write"]["repeat_rate"] == 0
    assert current["by_cause"]["approval"]["repeat_rate"] is None
    assert report["previous"]["failure_recurrence"]["by_cause"]["timeout"]["repeat_rate"] == 0


def test_weekly_recurrence_excludes_partial_or_unrecognized_classifications():
    home = get_hermes_home()
    for group in ("partial", "unexpected", "missing"):
        turn = Turn(group)
        for _ in range(2):
            turn.tool("terminal", {}, "error", {"timed_out": True}, 1)
        turn.tool("write_file", {}, "error", {"stale_write_blocked": True}, 1)
        record(home, turn, "completed", 1)
    with database(home) as conn:
        conn.execute("DELETE FROM tool_failures WHERE turn_id = 3 OR (turn_id = 1 AND cause = 'stale_write')")
        conn.execute("UPDATE tool_failures SET cause = 'private-value' WHERE turn_id = 2 AND cause = 'stale_write'")
    result = ledger._weekly(home, SimpleNamespace(skill=None))["current"]["failure_recurrence"]
    assert result["error_turns"] == result["incomplete_turns"] == 3
    assert result["by_cause"]["timeout"]["repeat_rate"] is None
    assert "private-value" not in json.dumps(result)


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


def test_weekly_selection_counts_each_turn_once_and_scopes_only_the_load():
    home = get_hermes_home()
    observer = Observer()
    for first, skills in ((True, ("private-alpha", "private-alpha", "private-beta")),
                          (True, ("private-beta",)), (False, ()), (False, ("private-alpha",))):
        observer.begin(turn_id="private-turn", session_id="private-chat", is_first_turn=first)
        for name in skills:
            observer.tool(turn_id="private-turn", tool_name="skill_view", status="ok",
                          result=json.dumps({"success": True, "name": name, "content": "private-body"}))
        observer.tool(turn_id="private-turn", tool_name="read_file", status="ok")
        observer.end(turn_id="private-turn", completed=True)
    ledger.rate(home, 1, "verified")
    ledger.rate(home, 2, "needs_correction")
    ledger.rate(home, 3, "rejected")
    result = ledger._weekly(home, SimpleNamespace(skill=None))["current"]["skill_selection"]
    first = result["first_turn"]
    assert first["turns"] == 2 and first["session_groups"] == 1
    assert first["load_rate"] == 1
    assert first["with_load"] == {"turns": 2, "reviewed": 2, "verified": 1, "verified_rate": 0.5}
    later = result["continuation"]
    assert later["load_rate"] == 0.5
    assert later["with_load"]["verified_rate"] is None
    assert later["without_load"]["verified_rate"] == 0
    filtered = ledger._weekly(home, SimpleNamespace(skill="private-alpha"))["current"]["skill_selection"]
    assert filtered["first_turn"]["load_rate"] == 0.5
    assert filtered["first_turn"]["with_load"]["verified_rate"] == 1
    assert filtered["first_turn"]["without_load"]["verified_rate"] == 0
    with database(home) as conn:
        assert "private-" not in "\n".join(conn.iterdump()) + json.dumps(filtered)


def test_weekly_selection_separates_legacy_turns_and_ignores_stubs_and_references(monkeypatch):
    home = get_hermes_home()
    observer = Observer()
    stamp = int(time.time()) - 7 * 86400
    monkeypatch.setattr(ledger, "time", SimpleNamespace(time=lambda: stamp))
    record(home, Turn("legacy"), "completed", 0)
    stamp += 7 * 86400
    for first, interrupted in ((True, False), (False, True), ("false", False)):
        observer.begin(turn_id="turn", is_first_turn=first)
        for extra in ({"status": "unchanged"}, {"file": "example.md"}, {"success": False}):
            observer.tool(turn_id="turn", tool_name="skill_view", status="ok",
                          result={"success": True, "name": "example", **extra})
        observer.tool(turn_id="turn", tool_name="terminal", status="error", result={"exit_code": 1})
        observer.end(turn_id="turn", completed=False, interrupted=interrupted, failed=True)
    report = ledger._weekly(home, SimpleNamespace(skill=None))
    previous = report["previous"]["skill_selection"]
    assert previous["unmeasured_turns"] == 1 and previous["first_turn"]["load_rate"] is None
    current = report["current"]["skill_selection"]
    assert current["unmeasured_turns"] == 1 and current["continuation"]["turns"] == 0
    assert current["first_turn"]["turns"] == 1 and current["first_turn"]["load_rate"] == 0
