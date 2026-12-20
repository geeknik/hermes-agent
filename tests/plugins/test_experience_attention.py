import argparse
import json
import sqlite3
import time
from collections import Counter
from types import SimpleNamespace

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
    assert row["weekly"] and row["command"] == "hermes improve readiness"
    assert "20" in row["message"] and "review" in row["message"].lower()
    with database(home) as conn:
        conn.execute("UPDATE turns SET verdict='verified'")
    row = next(item for item in attention() if item["id"] == "benchmark")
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


def test_pre_inference_digest_does_not_migrate_ledger():
    home = get_hermes_home()
    record(home, Turn("legacy", calls=2), "completed", 1)
    with database(home) as conn:
        conn.execute("DROP TABLE inference_turns")
        conn.execute("DROP TABLE tool_failures")
    assert [item["id"] for item in attention()] == ["coding"]
    with sqlite3.connect(home / "experience-ledger" / "turns.sqlite3") as conn:
        assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name IN ('inference_turns','tool_failures')").fetchone()
