"""Read-only advice for the local operator. Never claim a replay or mutate a trial."""

import sqlite3
import time
from contextlib import closing

from hermes_constants import get_hermes_home

from .ledger import _MIN_GROUPS, _MIN_TURNS, _WEEK, _week


def _item(key: str, message: str, command: str = "weekly", weekly: bool = False) -> dict:
    return {"id": key, "message": message, "command": f"hermes improve {command}", "weekly": weekly}


def _digest(current: dict, previous: dict):
    if not current["turns"] and current["skills"] is None:
        return
    regressions = []
    for label, rate, count in (("tool errors", "tool_error_rate", "tool_calls"),
                               ("repeat reads", "repeated_read_rate", "reads")):
        if min(current[count], previous[count]) >= 20 and current[rate] >= round(previous[rate] + 0.05, 4):
            regressions.append(label)
    if regressions:
        yield _item("regression", "Higher rates than last week for " + " and ".join(regressions))
    parts = [f'Coding turns {current["turns"]}']
    for label, count, total in (("tool errors", "tool_errors", "tool_calls"),
                                ("repeat reads", "repeated_reads", "reads"),
                                ("verified", "verified", "reviewed")):
        if current[total]:
            parts.append(f"{label} {current[count]}/{current[total]}")
    if not current["reviewed"]:
        parts.append("no operator reviews")
    summary = ", ".join(parts)
    if current["skills"]:
        edits, loads = current["skills"]["patches"], current["skills"]["uses"]
        summary += f", {edits} skill edit{'s' if edits != 1 else ''}, {loads} skill load{'s' if loads != 1 else ''}"
    if not previous["turns"]:
        summary += ". No prior coding sample"
    yield _item("coding", summary, weekly=True)


def _recommend(conn: sqlite3.Connection, end: int):
    counts = conn.execute(
        "SELECT count(*), count(DISTINCT session_tag) FROM turns WHERE recorded > ? AND recorded <= ?"
        " AND state != 'interrupted' AND errors >= 2", (end - _WEEK, end),
    ).fetchone()
    if counts[0] >= _MIN_TURNS and counts[1] >= _MIN_GROUPS:
        yield _item("tools", "Repeated tool errors across session groups. Inspect examples before changing guidance",
                    "patterns")


def _advice(conn: sqlite3.Connection):
    tables = {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('hypotheses','automation','lean_turns','skill_events')"
    )}
    if "automation" in tables:
        row = conn.execute("SELECT decision, outcome, permit FROM automation WHERE singleton=1").fetchone()
        if row and row["outcome"] == "failed":
            yield _item("replay", "Last scheduled replay failed. Review the outcome", "automation")
        if row and row["decision"] == "awaiting_budget" and not row["permit"]:
            yield _item("budget", "Replay awaits optional paid authorization. Check the allowance", "automation")
        elif row and row["decision"] == "awaiting_fresh_evidence":
            yield _item("evidence", "Replay needs more independent observations", "shadow", True)
    if "hypotheses" in tables:
        pending = conn.execute("SELECT count(*) FROM hypotheses WHERE state='proposed'").fetchone()[0]
        if pending:
            yield _item("plans", f"{pending} open coding experiment{'s' if pending != 1 else ''} to inspect", "history")
    if {"lean_turns", "skill_events"} <= tables:
        end = int(time.time())
        yield from _recommend(conn, end)
        yield from _digest(_week(conn, end, None), _week(conn, end - _WEEK, None))


def attention() -> list[dict]:
    path = get_hermes_home() / "experience-ledger" / "turns.sqlite3"
    if path.parent.is_symlink() or path.is_symlink() or not path.is_file():
        return []
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.1)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA trusted_schema=OFF")
            conn.execute("BEGIN")
            return list(_advice(conn))
    except (sqlite3.Error, ValueError, TypeError, OverflowError):
        return [_item("ledger", "Coding measurements unavailable", "status")]
