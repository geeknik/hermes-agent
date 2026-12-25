import argparse
import json
import sqlite3
import sys
import time
from collections import Counter
from types import SimpleNamespace

import pytest

from hermes_constants import get_hermes_home
from plugins.experience_ledger import Turn, register
from plugins.experience_ledger.ledger import database, observe_skill, patterns, record
from plugins.experience_ledger import automation
from plugins.experience_ledger.attention import attention


def test_recommendation_requires_independent_sessions_and_no_active_change():
    home = get_hermes_home()
    for _ in range(3):
        record(home, Turn("first", calls=3, errors=2, failures=Counter(timeout=2)), "completed", 1)
    assert "tools" not in {row["id"] for row in attention()}
    other = Turn("other", calls=3, errors=2, failures=Counter(timeout=2))
    record(home, other, "interrupted", 1)
    assert "tools" not in {row["id"] for row in attention()}
    record(home, other, "completed", 1)
    reminder, = [row for row in attention() if row["id"] == "tools"]
    assert reminder["command"] == "hermes improve patterns"
    finding, = patterns(home)["findings"]
    assert finding["signal"] == "tool_timeout" and "timeout" in reminder["message"]
    with database(home) as conn:
        assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name='hypotheses'").fetchone()
        conn.execute("UPDATE turns SET recorded=recorded-604801 WHERE session_tag='other'")
    assert "tools" not in {row["id"] for row in attention()}


def test_unrelated_failures_do_not_point_to_an_empty_patterns_report():
    home = get_hermes_home()
    for group, cause in (("a", "timeout"), ("b", "approval"), ("c", "arguments")):
        for counts in (Counter(execution=2), Counter(unknown=2), Counter(timeout=1, approval=1),
                       Counter({cause: 2}), Counter()):
            record(home, Turn(group, calls=3, errors=2, failures=counts), "completed", 1)
    assert patterns(home)["findings"] == []
    assert "tools" not in {row["id"] for row in attention()}


def test_read_only_digest_and_threshold():
    home = get_hermes_home()
    hooks = {}
    register(SimpleNamespace(register_hook=hooks.__setitem__, register_cli_command=lambda **kwargs: None))
    report = hooks["on_attention"]
    assert report() == []
    record(home, Turn("prior", calls=20), "completed", 1)
    with database(home) as conn:
        conn.execute("UPDATE turns SET recorded=recorded-604801")
        automation.status(conn)
        conn.execute("UPDATE automation SET decision='awaiting_budget'")
    record(home, Turn("current", calls=19, errors=1), "completed", 1)
    assert {r["id"] for r in report()} == {"coding", "budget"}
    record(home, Turn("current", calls=1), "completed", 1)
    assert {r["id"] for r in report()} == {"coding", "budget", "regression"}
    with database(home) as conn:
        assert automation.status(conn)["last_attempt"] is None


def test_later_idle_check_preserves_failed_attempt_as_weekly_history(monkeypatch):
    monkeypatch.setattr(time, "time", lambda: 1797782453)
    home = get_hermes_home()
    with database(home) as conn:
        automation.status(conn)
        conn.execute("UPDATE automation SET attempted=1797523252, outcome='failed', "
                     "checked=1797782452, decision='no_eligible_work'")
        status = automation.status(conn)
        assert status["last_attempt_utc"] == "2026-12-17T16:00:52Z"
        assert status["last_check_utc"] == "2026-12-20T16:00:52Z"
        assert status["outcome"] == "failed" and status["replays_remaining"] == 0
        conn.execute("DROP TABLE scheduled_attempt")
    item, = [r for r in attention() if r["id"] == "replay"]
    assert item["weekly"] and "no eligible work" in item["message"]
    assert "2026-12-17" in item["message"] and "2026-12-20" in item["message"]
    assert "authorization" in item["message"] and len(item["message"]) <= 220
    with database(home) as conn:
        assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name='scheduled_attempt'").fetchone()


def test_old_replay_needs_recent_idle_check_to_leave_attention(monkeypatch):
    home = get_hermes_home()
    now = 1798128052
    monkeypatch.setattr(time, "time", lambda: now)
    with database(home) as conn:
        automation.status(conn)
        conn.execute("UPDATE automation SET attempted=?, outcome='failed', checked=?, decision='no_eligible_work'",
                     (now - 604800, now - 60))
    assert "replay" not in {r["id"] for r in attention()}
    with database(home) as conn:
        status = automation.status(conn)
        assert status["outcome"] == "failed" and status["replays_remaining"] == 0
        conn.execute("UPDATE automation SET decision='awaiting_budget'")
    assert {"budget", "replay"} <= {r["id"] for r in attention()}
    with database(home) as conn:
        conn.execute("UPDATE automation SET decision='no_eligible_work', attempted=?, checked=?",
                     (now - 1209600, now - 604801))
    assert "replay" in {r["id"] for r in attention()}


def test_reconciliation_or_unreliable_check_time_keeps_failure_immediate():
    home = get_hermes_home()
    for decision, checked in (("reconciled", 120), ("no_eligible_work", 100),
                              ("no_eligible_work", 2**62), ("private-value", 120)):
        with database(home) as conn:
            automation.status(conn)
            conn.execute("UPDATE automation SET attempted=100, outcome='failed', checked=?, decision=?",
                         (checked, decision))
            conn.execute("INSERT OR REPLACE INTO scheduled_attempt VALUES(1, 'id', 1, 'storage')")
        item, = [r for r in attention() if r["id"] == "replay"]
        assert not item["weekly"] and "disk space" in item["message"]
        assert "private-value" not in item["message"]


def test_skill_edits_and_loads_are_independent_counts():
    observe_skill("patched", "alpha")
    assert "1 skill edit, 0 skill loads" in next(row["message"] for row in attention() if row["id"] == "coding")
    observe_skill("edited", "alpha")
    observe_skill("loaded", "beta")
    assert "2 skill edits, 1 skill load" in next(row["message"] for row in attention() if row["id"] == "coding")


def _metered_turn(group, requests, duration=1, cached=60, tokens=120):
    turn = Turn(group, requests=requests, metered=requests, tokens=requests * tokens)
    for _ in range(requests):
        turn.inference.observe({"prompt_tokens": 100, "cache_read_tokens": cached}, tokens,
                               duration, 100, 100 + duration / 4)
    return turn


def test_inference_trends_need_two_well_measured_windows():
    home = get_hermes_home()
    for i in range(5):
        record(home, _metered_turn(str(i), 4), "completed", 1)
    with database(home) as conn:
        conn.execute("UPDATE turns SET recorded=recorded-604801, verdict='verified'")
    for i in range(5):
        record(home, _metered_turn(str(i), 4, 1.5, 45, 180), "completed", 1)
    with database(home) as conn:
        conn.execute("UPDATE turns SET verdict='verified'")
    row = next(item for item in attention() if item["id"] == "inference")
    assert row["weekly"] and row["command"] == "hermes improve weekly"
    assert len(row["message"]) <= 220
    for label in ("response", "first chunk", "cache", "tokens/verified"):
        assert label in row["message"].lower()
    record(home, Turn("legacy", requests=20), "completed", 1)
    with database(home) as conn:
        conn.execute("UPDATE turns SET verdict='unrated'")
    assert "inference" not in {item["id"] for item in attention()}


def test_benchmark_readiness_requires_complete_distinct_turns(capsys):
    home = get_hermes_home()
    for i in range(19):
        record(home, _metered_turn(str(i), 1), "completed", 1)
    record(home, _metered_turn("paused", 1), "interrupted", 1)
    record(home, Turn("missing", requests=1), "completed", 1)
    assert "benchmark" not in {item["id"] for item in attention()}
    record(home, _metered_turn("last", 1), "completed", 1)
    row = next(item for item in attention() if item["id"] == "benchmark")
    assert row["weekly"] and row["command"] == "hermes improve review"
    assert "20" in row["message"] and "review" in row["message"].lower()
    with database(home) as conn:
        conn.execute("UPDATE turns SET verdict='verified'")
    row = next(item for item in attention() if item["id"] == "benchmark")
    assert row["command"] == "hermes improve readiness"
    assert "confirm" in row["message"].lower() and "2 projects" in row["message"]
    cli = {}
    register(SimpleNamespace(register_hook=lambda *args: None, register_cli_command=cli.update))
    parser = argparse.ArgumentParser()
    cli["setup_fn"](parser)
    cli["handler_fn"](parser.parse_args(["readiness"]))
    result = json.loads(capsys.readouterr().out)
    assert result["reviewed"] == 20 and result["unrated"] == 0
    assert result["minimum_pairs"] == 10 and result["minimum_projects"] == 2
    assert result["recent_reviewed_ids"] == [22, *range(19, 0, -1)]
    with database(home) as conn:
        conn.execute("UPDATE turns SET recorded=?", (int(time.time()) - 30 * 86400 - 1,))
    assert "benchmark" not in {item["id"] for item in attention()}


def test_busy_session_does_not_hide_other_unreviewed_work(monkeypatch, capsys):
    home = get_hermes_home()
    for group in ["quiet-private", "second-private"] + ["busy-private"] * 21:
        record(home, _metered_turn(group, 1), "completed", 1)
    cli = {}
    register(SimpleNamespace(register_hook=lambda *args: None, register_cli_command=cli.update))
    parser = argparse.ArgumentParser()
    cli["setup_fn"](parser)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda: "1 verified")
    cli["handler_fn"](parser.parse_args(["review"]))
    output = capsys.readouterr()
    assert json.loads(output.out) == {"id": 1, "verdict": "verified"}
    assert "private" not in output.err
    cli["handler_fn"](parser.parse_args(["readiness"]))
    report = json.loads(capsys.readouterr().out)
    assert report["recent_unrated_ids"] == [*range(23, 4, -1), 2]
    assert report["reviewed_session_groups"] == 1 and report["measured_session_groups"] == 3
    assert "private" not in str(report)
    reminder = next(r for r in attention() if r["id"] == "benchmark")
    assert "1/3 session groups" in reminder["message"]


def test_turn_review_finds_only_this_live_chat_without_writing(monkeypatch, tmp_path):
    hooks, commands = {}, {}
    ctx = SimpleNamespace(register_hook=hooks.__setitem__, register_cli_command=lambda **kwargs: None,
                          register_command=lambda name, handler, **kwargs: commands.update({name: handler}))
    register(ctx)
    lookup = commands["turn-review"]
    home = get_hermes_home()
    assert "No coding turn" in lookup("", platform="local", session_id="private")
    assert not (home / "experience-ledger").exists()
    for session in ("private", "other", "private", "other"):
        hooks["pre_llm_call"](turn_id="turn", session_id=session, platform="cli")
        hooks["post_tool_call"](turn_id="turn", tool_name="terminal", args={"command": "pytest -q | tail"},
                                status="ok", result={"exit_code": 0, "pipeline_status": [1, 0]})
        hooks["on_session_end"](turn_id="turn", completed=True)

    path = home / "experience-ledger" / "turns.sqlite3"
    before = path.read_bytes()
    for platform in ("local", "cli", "tui", "desktop"):
        result = lookup("", platform=platform, session_id="private")
        assert "hermes improve review 3" in result and "nonzero_exit" in result
        assert "private" not in result and "pytest" not in result
    assert "hermes improve review 4" in lookup("", platform="local", session_id="other")
    for args, platform, session in (("4 verified", "local", "private"), ("", "telegram", "private"),
                                    ("", "cli", ""), ("", "cli", "unknown")):
        assert "hermes improve review 3" not in lookup(args, platform=platform, session_id=session)
    assert path.read_bytes() == before
    register(ctx)
    assert "No coding turn" in commands["turn-review"]("", platform="local", session_id="private")
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "other-profile"))
    assert "No coding turn" in lookup("", platform="cli", session_id="private")


def test_review_by_id_is_interactive_and_never_falls_back(monkeypatch, capsys):
    home = get_hermes_home()
    record(home, Turn("hidden", calls=1), "completed", 1)
    record(home, _metered_turn("newer", 1), "completed", 1)
    cli = {}
    register(SimpleNamespace(register_hook=lambda *args: None, register_cli_command=cli.update))
    parser = argparse.ArgumentParser()
    cli["setup_fn"](parser)

    def review(number):
        cli["handler_fn"](parser.parse_args(["review", str(number)]))
        return capsys.readouterr()

    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stderr, "isatty", lambda: False)
    with pytest.raises(SystemExit, match="visible"):
        review(1)
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda: "")
    assert json.loads(review(1).out)["state"] == "cancelled"
    monkeypatch.setattr("builtins.input", lambda: "2 verified")
    with pytest.raises(SystemExit):
        review(1)
    capsys.readouterr()
    monkeypatch.setattr("builtins.input", lambda: "needs_correction")
    output = review(1)
    assert json.loads(output.out) == {"id": 1, "verdict": "needs_correction"}
    assert "Turn 1" in output.err and "hidden" not in output.err
    assert json.loads(review(1).out)["state"] == json.loads(review(99).out)["state"] == "empty"
    with database(home) as conn:
        assert conn.execute("SELECT verdict FROM turns WHERE id = 2").fetchone()[0] == "unrated"


def test_guided_review_only_rates_a_displayed_turn(monkeypatch, capsys):
    home = get_hermes_home()
    turn = _metered_turn("hidden-session", 1)
    turn.tool("terminal", {"command": "ruff check private"}, "ok", {"exit_code": 0}, 1)
    record(home, turn, "completed", 1)
    record(home, Turn("not-measured"), "completed", 1)
    cli = {}
    register(SimpleNamespace(register_hook=lambda *args: None, register_cli_command=cli.update))
    parser = argparse.ArgumentParser()
    cli["setup_fn"](parser)

    def review():
        cli["handler_fn"](parser.parse_args(["review"]))

    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    with pytest.raises(SystemExit, match="interactive"):
        review()
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda: "")
    review()
    output = capsys.readouterr()
    assert json.loads(output.out)["state"] == "cancelled"
    assert "lint" in output.err and "zero_exit" in output.err and "UTC" in output.err
    assert "private" not in output.err and "hidden-session" not in output.err
    monkeypatch.setattr("builtins.input", lambda: "2 verified")
    with pytest.raises(SystemExit, match="displayed"):
        review()
    monkeypatch.setattr("builtins.input", lambda: "1 needs_correction")
    review()
    assert json.loads(capsys.readouterr().out) == {"id": 1, "verdict": "needs_correction"}
    review()
    assert json.loads(capsys.readouterr().out)["state"] == "empty"


def test_review_inspection_groups_turns_without_exposing_session_or_tool_data(monkeypatch, capsys):
    home = get_hermes_home()
    for group in ("hidden", "other-private", "hidden"):
        turn = _metered_turn(group, 2)
        turn.tool("read_file", {"path": "private.py"}, "ok", {}, 1)
        turn.tool("terminal", {"command": "pytest"}, "error", {"exit_code": 1, "output": "private"}, 1)
        record(home, turn, "completed", 73000)
    with database(home) as conn:
        conn.execute("INSERT INTO tool_failures VALUES (3, 'private', 42)")
    cli = {}
    register(SimpleNamespace(register_hook=lambda *args: None, register_cli_command=cli.update))
    parser = argparse.ArgumentParser()
    cli["setup_fn"](parser)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
    answers = iter(["3", ""])
    monkeypatch.setattr("builtins.input", lambda: next(answers))
    cli["handler_fn"](parser.parse_args(["review"]))
    output = capsys.readouterr()
    assert json.loads(output.out)["state"] == "cancelled"
    rows = [line.split() for line in output.err.splitlines() if "nonzero_exit" in line]
    assert [row[:2] for row in rows] == [["3", "A"], ["2", "B"], ["1", "A"]]
    assert "73s" in output.err and "Reads" in output.err
    assert "execution (1)" in output.err and "1 nonzero" in output.err
    assert "private" not in output.err and "hidden" not in output.err
    with database(home) as conn:
        assert conn.execute("SELECT count(*) FROM turns WHERE verdict='unrated'").fetchone()[0] == 3


def test_guided_review_preserves_concurrent_verdict(monkeypatch):
    home = get_hermes_home()
    record(home, _metered_turn("group", 1), "completed", 1)
    cli = {}
    register(SimpleNamespace(register_hook=lambda *args: None, register_cli_command=cli.update))
    parser = argparse.ArgumentParser()
    cli["setup_fn"](parser)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)

    def concurrent_review():
        with database(home) as conn:
            conn.execute("UPDATE turns SET verdict='rejected'")
        return "1 verified"

    monkeypatch.setattr("builtins.input", concurrent_review)
    with pytest.raises(SystemExit, match="changed"):
        cli["handler_fn"](parser.parse_args(["review"]))
    with database(home) as conn:
        assert conn.execute("SELECT verdict FROM turns").fetchone()[0] == "rejected"


def test_pre_inference_digest_does_not_migrate_ledger():
    home = get_hermes_home()
    record(home, Turn("legacy", calls=2), "completed", 1)
    with database(home) as conn:
        conn.execute("DROP TABLE inference_turns")
        conn.execute("DROP TABLE tool_failures")
    assert [item["id"] for item in attention()] == ["coding"]
    with sqlite3.connect(home / "experience-ledger" / "turns.sqlite3") as conn:
        assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name IN ('inference_turns','tool_failures')").fetchone()
