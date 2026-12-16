"""Classify one tool failure once. Retain fixed counters only."""

import json
import sqlite3
from collections import Counter

CAUSES = ("approval", "stale_write", "arguments", "timeout", "prerequisite", "execution", "unknown")


def classify(name: str, result: object) -> str:
    if isinstance(result, str) and len(result) <= 131072:
        try:
            result = json.loads(result)
        except (ValueError, RecursionError):
            return "unknown"
    if not isinstance(result, dict):
        return "unknown"
    if name == "write_file" and result.get("stale_write_blocked") is True:
        return "stale_write"
    error, output = result.get("error"), result.get("output")
    message = " ".join(v[:2048].lower() for v in (error, output) if isinstance(v, str))
    code = result.get("exit_code")
    if "approval" in message and ("unattended" in message or "blocked" in message):
        return "approval"
    if result.get("timed_out") is True or "timed out" in message or "timeout expired" in message:
        return "timeout"
    if isinstance(error, str) and any(part in error[:2048].lower() for part in (
        "missing required argument", "invalid argument", "unexpected keyword argument", "schema validation",
    )):
        return "arguments"
    if name in ("terminal", "execute_code") and type(code) is int and code > 0 and "session_id" not in result:
        if name == "terminal" and any(part in message for part in (
            "no such file or directory", "command not found", "no module named",
        )):
            return "prerequisite"
        return "execution"
    return "unknown"


def ensure_table(conn: sqlite3.Connection) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS tool_failures ("
                 "turn_id INTEGER REFERENCES turns(id) ON DELETE CASCADE,"
                 "cause TEXT NOT NULL, hits INTEGER NOT NULL, PRIMARY KEY(turn_id, cause))")


def save(conn: sqlite3.Connection, number: int, counts: Counter) -> None:
    conn.executemany("INSERT INTO tool_failures VALUES (?, ?, ?)",
                     [(number, key, counts[key]) for key in CAUSES if counts[key]])


def totals(conn: sqlite3.Connection) -> dict:
    counts = dict(conn.execute(
        "SELECT cause, sum(hits) FROM tool_failures JOIN turns ON turns.id = turn_id"
        " WHERE state != 'interrupted' GROUP BY cause"
    ))
    return {key: counts.get(key, 0) for key in CAUSES}


def recurring(conn: sqlite3.Connection) -> dict[str, set[int]]:
    """Keep old aggregate counters out of experiment selection."""
    signals = {
        "approval": "approval_required", "stale_write": "stale_write", "timeout": "tool_timeout",
        "arguments": "multiple_tool_errors", "prerequisite": "multiple_nonzero_exits",
    }
    affected = {signal: set() for signal in signals.values()}
    for number, cause in conn.execute("SELECT turn_id, cause FROM tool_failures WHERE hits >= 2"):
        if cause in signals:
            affected[signals[cause]].add(number)
    return affected
