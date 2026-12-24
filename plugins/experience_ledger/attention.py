"""Read-only advice for the local operator. Never claim a replay or mutate a trial."""

import sqlite3
import time
from contextlib import closing

from hermes_constants import get_hermes_home

from . import automation, evidence, inference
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
    # One row per (turn_id, cause). Keep startup read-only and aggregate in SQLite.
    rows = conn.execute(
        "SELECT cause, count(*) AS affected, count(DISTINCT session_tag) AS groups_seen"
        " FROM tool_failures JOIN turns ON turns.id = turn_id"
        " WHERE recorded > ? AND recorded <= ? AND state != 'interrupted' AND hits >= ?"
        " GROUP BY cause HAVING affected >= ? AND groups_seen >= ? ORDER BY affected DESC, cause",
        (end - _WEEK, end, evidence.MIN_CAUSE_HITS, _MIN_TURNS, _MIN_GROUPS),
    )
    for cause, turns, groups in rows:
        if cause in evidence.RECOVERY_CAUSES.values():
            label = cause.replace("_", " ")
            yield _item("tools", f"Repeated tool failures ({label}) in {turns} turns across {groups} session groups "
                        "this week. Inspect examples before changing guidance", "patterns")
            return


def _covered(window: dict, samples: str) -> bool:
    return window[samples] >= 20 and window[samples] * 5 >= window["responses"] * 4


def _trends(current: dict, previous: dict):
    changes = []
    for label, metric, samples, floor in (
        ("response", "mean_response_ms", "timed_responses", 100),
        ("first chunk", "mean_first_chunk_ms", "streamed_samples", 50),
        ("tokens/verified", "tokens_per_verified_task", None, 0),
    ):
        if samples:
            if not (_covered(current, samples) and _covered(previous, samples)):
                continue
        elif min(current["verified_tasks"], previous["verified_tasks"]) < 5:
            continue
        old, new = previous[metric], current[metric]
        if old and new is not None and abs(new - old) >= max(floor, old * 0.2):
            delta = (new - old) / old
            change = f"{delta:+.0%}" if delta <= 99 else ">9900%"
            changes.append(f"{label} {change}")
    if all(_covered(window, "cache_samples") for window in (current, previous)):
        old, new = previous["cache_read_fraction"], current["cache_read_fraction"]
        if old is not None and new is not None:
            points = round((new - old) * 100, 6)
            if abs(points) >= 10:
                changes.append(f"cache {points:+.0f} pp")
    if changes:
        yield _item("inference", "Vs prior week, " + ", ".join(changes) + ". Workloads may differ.", weekly=True)


def _benchmark(info: dict):
    pairs, projects = info["minimum_pairs"], info["minimum_projects"]
    reviewed = info["reviewed"]
    total = reviewed + info["unrated"]
    if total < 2 * pairs:
        return
    if reviewed < 2 * pairs:
        message = (f"{total} measured turns, {reviewed} reviewed across "
                   f"{info['reviewed_session_groups']}/{info['measured_session_groups']} session groups. "
                   f"Review {2 * pairs - reviewed} more turns before matching tasks.")
        yield _item("benchmark", message, "review", True)
    else:
        message = f"{reviewed} reviewed turns. Confirm {pairs} matched task pairs across {projects} projects before benchmarking."
        yield _item("benchmark", message, "readiness", True)


def _historical_idle_failure(row: sqlite3.Row) -> bool:
    now = int(time.time())
    attempted, checked = row["attempted"], row["checked"]
    return (row["decision"] == "no_eligible_work"
            and isinstance(attempted, int) and isinstance(checked, int)
            and 0 < attempted <= now - _WEEK < checked <= now)


def _advice(conn: sqlite3.Connection):
    tables = {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name IN "
        "('hypotheses','automation','scheduled_attempt','lean_turns','skill_events','inference_turns','tool_failures')"
    )}
    if "automation" in tables:
        row = conn.execute("SELECT * FROM automation WHERE singleton=1").fetchone()
        if row and row["outcome"] == "failed" and not _historical_idle_failure(row):
            advice = automation.diagnosis(conn)["next_step"] if "scheduled_attempt" in tables else "No diagnosis recorded."
            times = automation.timeline(row)
            attempt = times["last_attempt_utc"]
            later = times["later_check_without_replay"]
            message = f"Replay failed ({attempt})." if attempt else "Last scheduled replay failed."
            if later:
                message += f" Check {times['last_check_utc']} ({later})."
            yield _item("replay", f"{message} {advice} Retry requires authorization.", "automation", bool(later))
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
        if "tool_failures" in tables:
            yield from _recommend(conn, end)
        available = "inference_turns" in tables
        current = _week(conn, end, None, has_inference=available)
        previous = _week(conn, end - _WEEK, None, has_inference=available)
        yield from _digest(current, previous)
        if available:
            yield from _trends(current["inference"], previous["inference"])
            yield from _benchmark(inference.readiness(conn, end))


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
