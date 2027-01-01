"""Measure tool failures and skill loads without retaining tool payloads."""

import json
import sqlite3
from collections import Counter
from itertools import groupby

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


MIN_CAUSE_HITS = 2
RECOVERY_CAUSES = {
    "approval_required": "approval", "stale_write": "stale_write", "tool_timeout": "timeout",
    "multiple_tool_errors": "arguments", "multiple_nonzero_exits": "prerequisite",
}


def recurring(conn: sqlite3.Connection) -> dict[str, set[int]]:
    """Keep old aggregate counters out of experiment selection."""
    signals = {cause: signal for signal, cause in RECOVERY_CAUSES.items()}
    affected = {signal: set() for signal in signals.values()}
    for number, cause in conn.execute("SELECT turn_id, cause FROM tool_failures WHERE hits >= ?", (MIN_CAUSE_HITS,)):
        if cause in signals:
            affected[signals[cause]].add(number)
    return affected


def failure_recurrence(conn: sqlite3.Connection, start: int, end: int) -> dict:
    """Measure repeats conditional on seeing a cause, never inferring a retry or a verdict."""
    rows = conn.execute(
        "SELECT id, session_tag, errors, cause, hits FROM turns LEFT JOIN tool_failures ON turn_id = id"
        " WHERE state != 'interrupted' AND errors > 0 AND recorded > ? AND recorded <= ? ORDER BY id",
        (start, end),
    )
    affected, repeated, additional = Counter(), Counter(), Counter()
    groups: dict[str, set[str]] = {cause: set() for cause in CAUSES}
    error_turns = incomplete = 0
    for (_, session, errors), items in groupby(rows, key=lambda row: row[:3]):
        error_turns += 1
        # Older collectors recorded the total without attributing every error.
        counts = {cause: hits for *_, cause, hits in items}
        if (any(cause not in groups or type(hits) is not int or hits <= 0 for cause, hits in counts.items())
                or sum(counts.values()) != errors):
            incomplete += 1
            continue
        for cause, hits in counts.items():
            affected[cause] += 1
            additional[cause] += hits - 1
            if hits >= MIN_CAUSE_HITS:
                repeated[cause] += 1
                groups[cause].add(session)
    return {
        "error_turns": error_turns, "incomplete_turns": incomplete,
        "by_cause": {
            cause: {
                "affected_turns": affected[cause], "repeated_turns": repeated[cause],
                "repeated_session_groups": len(groups[cause]), "additional_errors": additional[cause],
                "repeat_rate": round(repeated[cause] / affected[cause], 4) if affected[cause] else None,
            }
            for cause in CAUSES
        },
    }


def loaded_name(result: object) -> str | None:
    if isinstance(result, str) and len(result) <= 131072:
        try:
            result = json.loads(result)
        except (ValueError, RecursionError):
            return None
    if not isinstance(result, dict) or result.get("success") is not True or "file" in result:
        return None
    if result.get("status") == "unchanged":
        return None
    name = result.get("name")
    return name if isinstance(name, str) and 1 <= len(name) <= 512 else None


def _reviews(verdicts: Counter) -> dict:
    turns = verdicts.total()
    reviewed = turns - verdicts["unrated"]
    verified = verdicts["verified"]
    return {"turns": turns, "reviewed": reviewed, "verified": verified,
            "verified_rate": round(verified / reviewed, 4) if reviewed else None}


def skill_selection(conn: sqlite3.Connection, tag: bytes | None, start: int, end: int) -> dict:
    # Collapse loads before joining so multiple skills never multiply a turn's verdict.
    rows = conn.execute(
        "WITH loads AS (SELECT DISTINCT turn_id FROM skill_turns WHERE ? IS NULL OR tag = ?)"
        " SELECT first_turn, session_tag, verdict, loads.turn_id IS NOT NULL"
        " FROM turns LEFT JOIN skill_selection ON skill_selection.turn_id = turns.id"
        " LEFT JOIN loads ON loads.turn_id = turns.id"
        " WHERE recorded > ? AND recorded <= ? AND state != 'interrupted'",
        (tag, tag, start, end),
    )
    groups: dict[int, set[str]] = {0: set(), 1: set()}
    counts = {(first, loaded): Counter() for first in (0, 1) for loaded in (0, 1)}
    unknown = 0
    for first, group, verdict, loaded in rows:
        if first is None:
            unknown += 1
            continue
        groups[first].add(group)
        counts[first, loaded][verdict] += 1
    report: dict = {"unmeasured_turns": unknown}
    for first, key in ((1, "first_turn"), (0, "continuation")):
        with_load = _reviews(counts[first, 1])
        without_load = _reviews(counts[first, 0])
        turns = with_load["turns"] + without_load["turns"]
        report[key] = {
            "turns": turns, "session_groups": len(groups[first]),
            "load_rate": round(with_load["turns"] / turns, 4) if turns else None,
            "with_load": with_load, "without_load": without_load,
        }
    return report


def _outcomes(conn: sqlite3.Connection, tag: bytes, start: int, end: int) -> dict:
    # Exclude turns spanning a revision, including ambiguous same-second timestamps.
    rows = conn.execute(
        "SELECT id, calls, errors, verdict, state FROM turns JOIN skill_turns ON turn_id = id"
        " WHERE tag = ? AND state != 'interrupted' AND recorded <= ?"
        " AND recorded - (elapsed_ms + 999) / 1000 > ?", (tag, end, start),
    ).fetchall()
    ids = {r["id"] for r in rows}
    causes = Counter()
    for number, cause, hits in conn.execute(
        "SELECT turn_id, cause, hits FROM tool_failures JOIN skill_turns USING(turn_id) WHERE tag = ?", (tag,),
    ):
        if number in ids:
            causes[cause] += hits
    calls = sum(r["calls"] for r in rows)
    errors = sum(r["errors"] for r in rows)
    return {
        "turns": len(rows), "tool_calls": calls, "tool_errors": errors,
        "tool_error_rate": round(errors / calls, 4) if calls else None,
        "error_causes": dict(causes), "failed": sum(r["state"] == "failed" for r in rows),
        "reviewed": sum(r["verdict"] != "unrated" for r in rows),
        "verified": sum(r["verdict"] == "verified" for r in rows),
    }


def revision(conn: sqlite3.Connection, tag: bytes, start: int, end: int) -> dict | None:
    edits = conn.execute(
        "SELECT recorded FROM skill_events WHERE tag = ? AND patch = 1 AND recorded > ? AND recorded <= ?"
        " ORDER BY recorded DESC LIMIT 2", (tag, start, end),
    ).fetchall()
    if not edits:
        return None
    latest = edits[0][0]
    previous = edits[1][0] if len(edits) > 1 else start
    return {"edited_at": latest, "baseline_after": previous,
            "before": _outcomes(conn, tag, previous, latest - 1),
            "after": _outcomes(conn, tag, latest, end)}
