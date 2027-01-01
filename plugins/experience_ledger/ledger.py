"""Bounded profile-local experience ledger and operator controls."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import sys
import time
from collections.abc import Generator
from contextlib import closing, contextmanager
from dataclasses import fields
from pathlib import Path
from typing import TypedDict

from hermes_constants import get_hermes_home

from . import automation, evidence, inference, lean, priorities, recovery, rollout, shadow, suggestions
from .hypotheses import (
    Trial, TrialError, evaluate, history, plan_identity, propose, record_replay, replays, run_suite,
)

_VERDICTS = ("verified", "rejected", "needs_correction", "unrated")
_MIN_TURNS = 3
_MIN_GROUPS = 2
_WEEK = 7 * 86400
FEEDBACK_TTL = 300
_LOG = logging.getLogger(__name__)
_SCHEMA = """
CREATE TABLE IF NOT EXISTS turns (
    id INTEGER PRIMARY KEY AUTOINCREMENT, recorded INTEGER NOT NULL,
    session_tag TEXT NOT NULL, state TEXT NOT NULL, elapsed_ms INTEGER NOT NULL,
    calls INTEGER NOT NULL, errors INTEGER NOT NULL, reads INTEGER NOT NULL,
    repeats INTEGER NOT NULL, edits INTEGER NOT NULL, command_failures INTEGER NOT NULL,
    test_passes INTEGER NOT NULL, test_failures INTEGER NOT NULL,
    requests INTEGER NOT NULL, metered INTEGER NOT NULL, tokens INTEGER NOT NULL,
    tool_ms INTEGER NOT NULL, verdict TEXT NOT NULL DEFAULT 'unrated'
)
"""


@contextmanager
def database(home: Path) -> Generator[sqlite3.Connection]:
    folder = home / "experience-ledger"
    path = folder / "turns.sqlite3"
    folder.mkdir(mode=0o700, exist_ok=True)
    if folder.is_symlink() or path.is_symlink():
        raise OSError("Unexpected ledger link")
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        if not path.is_file() or path.is_symlink():
            raise
    else:
        os.close(fd)
    conn = sqlite3.connect(path, timeout=0.15)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute(_SCHEMA)
            shadow.ensure_table(conn)
            lean.ensure_table(conn)
            inference.ensure_table(conn)
            evidence.ensure_table(conn)
            recovery.ensure_table(conn)
            conn.execute("CREATE TABLE IF NOT EXISTS check_grades ("
                         "turn_id INTEGER PRIMARY KEY REFERENCES turns(id) ON DELETE CASCADE,"
                         "grade TEXT NOT NULL CHECK (grade IN ('zero_exit', 'nonzero_exit')))")
            # Existing grades (and concurrent older writers) only describe tests.
            conn.execute("CREATE TABLE IF NOT EXISTS check_kinds ("
                         "turn_id INTEGER PRIMARY KEY REFERENCES check_grades(turn_id) ON DELETE CASCADE,"
                         "kind TEXT NOT NULL CHECK (kind IN ('lint', 'build', 'typecheck', 'compile')))")
            conn.execute("CREATE TABLE IF NOT EXISTS check_coverage ("
                         "turn_id INTEGER PRIMARY KEY REFERENCES turns(id) ON DELETE CASCADE,"
                         "reason TEXT CHECK (reason IN ('mixed_exits', 'later_tool', 'unsupported_check',"
                         " 'prior_error', 'no_runner_observed', 'runner_mention_only')))")
            conn.execute("CREATE TABLE IF NOT EXISTS runner_mentions ("
                         "turn_id INTEGER PRIMARY KEY REFERENCES turns(id) ON DELETE CASCADE,"
                         "detail TEXT NOT NULL CHECK (detail IN ('background', 'no_exit',"
                         " 'invalid_result', 'compound', 'pipeline', 'other')))")
            # Missing rows mean the collector did not track pipeline evidence.
            conn.execute("CREATE TABLE IF NOT EXISTS check_sources ("
                         "turn_id INTEGER PRIMARY KEY REFERENCES turns(id) ON DELETE CASCADE,"
                         "pipeline_seen INTEGER NOT NULL CHECK (pipeline_seen IN (0, 1)),"
                         "final_source TEXT CHECK (final_source IN ('direct', 'pipeline')),"
                         "CHECK (final_source != 'pipeline' OR pipeline_seen = 1))")
            conn.execute("CREATE TABLE IF NOT EXISTS test_output ("
                         "turn_id INTEGER PRIMARY KEY REFERENCES turns(id) ON DELETE CASCADE,"
                         "signal TEXT NOT NULL CHECK (signal IN ('none', 'pass_seen', 'failure_seen', 'mixed')))")
            conn.execute("CREATE TABLE IF NOT EXISTS wrapper_status ("
                         "turn_id INTEGER PRIMARY KEY REFERENCES turns(id) ON DELETE CASCADE,"
                         "hint TEXT NOT NULL CHECK (hint IN ('none', 'zero_seen', 'nonzero_seen', 'mixed')))")
            conn.execute("CREATE TABLE IF NOT EXISTS skill_turns ("
                         "turn_id INTEGER REFERENCES turns(id) ON DELETE CASCADE, tag BLOB NOT NULL,"
                         "PRIMARY KEY(tag, turn_id))")
            # The tag-first primary key cannot locate a turn's links during cascading eviction.
            conn.execute("CREATE INDEX IF NOT EXISTS skill_turns_by_turn ON skill_turns(turn_id)")
            conn.execute("CREATE TABLE IF NOT EXISTS skill_selection ("
                         "turn_id INTEGER PRIMARY KEY REFERENCES turns(id) ON DELETE CASCADE,"
                         "first_turn INTEGER NOT NULL CHECK (first_turn IN (0, 1)))")
            _feedback_tables(conn)
            now = int(time.time())
            conn.execute("DELETE FROM turns WHERE recorded < ?", (now - 30 * 86400,))
            conn.execute("CREATE TABLE IF NOT EXISTS skill_events (id INTEGER PRIMARY KEY,"
                         " recorded INTEGER NOT NULL, tag BLOB NOT NULL, patch INTEGER NOT NULL)")
            conn.execute("CREATE INDEX IF NOT EXISTS skill_time ON skill_events(recorded)")
            conn.execute("DELETE FROM skill_events WHERE recorded <= ?", (now - 2 * _WEEK,))
            conn.execute("DELETE FROM skill_turns WHERE turn_id IN (SELECT id FROM turns WHERE recorded <= ?)",
                         (now - 2 * _WEEK,))
            yield conn
    finally:
        conn.close()


def _feedback_tables(conn: sqlite3.Connection) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS feedback_links ("
                 "turn_id INTEGER PRIMARY KEY REFERENCES turns(id) ON DELETE CASCADE,"
                 "began REAL NOT NULL, nonce BLOB NOT NULL, proof BLOB NOT NULL,"
                 "finished REAL NOT NULL, challenge BLOB)")
    # Keep only the observer's existing group tag for rate limiting. An offer
    # counts even when ignored or its underlying measurement ages out early.
    conn.execute("CREATE TABLE IF NOT EXISTS feedback_offers ("
                 "session_tag TEXT PRIMARY KEY, offered REAL NOT NULL)")
    now = time.time()
    conn.execute("DELETE FROM feedback_links WHERE finished <= ? OR finished > ?", (now - FEEDBACK_TTL, now))
    conn.execute("DELETE FROM feedback_offers WHERE offered <= ?", (now - 30 * 86400,))


def _link_feedback(conn: sqlite3.Connection, turn, number: int) -> None:
    # Even an ineligible newer turn invalidates an outstanding prompt.
    conn.execute("DELETE FROM feedback_links WHERE EXISTS ("
                 "SELECT 1 FROM turns WHERE id = feedback_links.turn_id AND session_tag = ?)", (turn.session,))
    if turn.feedback_link is None:
        return
    eligible = conn.execute(
        "SELECT 1" + inference._MEASURED + " AND id = ? AND state = 'completed'"
        " AND (edits > 0 OR EXISTS (SELECT 1 FROM check_grades WHERE turn_id = turns.id))",
        (number,),
    ).fetchone()
    if eligible:
        conn.execute("INSERT INTO feedback_links (turn_id, began, nonce, proof, finished) VALUES (?,?,?,?,?)",
                     (number, *turn.feedback_link, time.time()))
        conn.execute("DELETE FROM feedback_links WHERE turn_id <= ("
                     "SELECT turn_id FROM feedback_links ORDER BY turn_id DESC LIMIT 1 OFFSET 128)")


def record(home, turn, state, elapsed_ms):
    with database(home) as conn:
        inserted = conn.execute(
            "INSERT INTO turns (recorded, session_tag, state, elapsed_ms, calls, errors, reads, repeats,"
            " edits, command_failures, test_passes, test_failures, requests, metered, tokens, tool_ms) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (int(time.time()), turn.session, state, elapsed_ms, turn.calls, turn.errors, turn.reads,
             turn.repeats, turn.edits, turn.command_failures, turn.test_passes, turn.test_failures,
             turn.requests, turn.metered, turn.tokens, turn.tool_ms),
        )
        number = inserted.lastrowid
        if number is None:
            raise sqlite3.IntegrityError("Missing observation ID")
        if state == "completed":
            grade, reason = turn.check_result()
            if grade:
                conn.execute("INSERT INTO check_grades(turn_id, grade) VALUES (?, ?)", (number, grade))
                if turn.check_kind != "test":
                    conn.execute("INSERT INTO check_kinds VALUES (?, ?)", (number, turn.check_kind))
            conn.execute("INSERT INTO check_coverage(turn_id, reason) VALUES (?, ?)", (number, reason))
            if reason == "runner_mention_only" and turn.runner_mention is not None:
                conn.execute("INSERT INTO runner_mentions VALUES (?, ?)", (number, turn.runner_mention))
            conn.execute("INSERT INTO check_sources(turn_id, pipeline_seen, final_source) VALUES (?, ?, ?)",
                         (number, turn.pipeline_seen, turn.check_source if grade else None))
            conn.execute("INSERT INTO test_output(turn_id, signal) VALUES (?, ?)", (number, turn.test_output))
            conn.execute("INSERT INTO wrapper_status(turn_id, hint) VALUES (?, ?)", (number, turn.wrapper_status))
        evidence.save(conn, number, turn.failures)
        if turn.errors and state != "interrupted":
            turn.recovery.save(conn, number)
        for name in turn.loaded_skills:
            conn.execute("INSERT INTO skill_turns VALUES (?, ?)", (number, _skill_tag(conn, name)))
        if turn.is_first_turn is not None and state != "interrupted":
            conn.execute("INSERT INTO skill_selection VALUES (?, ?)", (number, turn.is_first_turn))
        if turn.rollout_id:
            rollout.observe(conn, turn.rollout_id, number, state)
        if turn.reads and state != "interrupted":
            turn.shadow.save(conn, number)
        turn.lean.save(conn, number)
        turn.inference.save(conn, number)
        _link_feedback(conn, turn, number)
        conn.execute("DELETE FROM turns WHERE id <= (SELECT id FROM turns ORDER BY id DESC LIMIT 1 OFFSET 5000)")


def status(home: Path) -> dict:
    with database(home) as conn:
        totals = conn.execute(
            "SELECT count(*) turns, count(DISTINCT session_tag) session_groups,"
            " sum(calls) tool_calls, sum(errors) tool_errors, sum(reads) reads, sum(repeats) repeated_reads,"
            " sum(edits) edits, sum(command_failures) nonzero_exits, sum(requests) responses,"
            " sum(test_passes) test_runs_zero_exit, sum(test_failures) test_runs_nonzero_exit,"
            " sum(metered) metered_responses, sum(tokens) reported_tokens, sum(elapsed_ms) elapsed_ms,"
            " sum(tool_ms) tool_ms FROM turns"
        ).fetchone()
        report = {key: value or 0 for key, value in dict(totals).items()}
        report["inference"] = inference.report(conn)
        report["turn_states"] = dict(conn.execute("SELECT state, count(*) FROM turns GROUP BY state"))
        report["operator_outcomes"] = dict(conn.execute("SELECT verdict, count(*) FROM turns GROUP BY verdict"))
        findings = _patterns(conn)
        report["recurring_patterns"] = [item["signal"] for item in findings["findings"]]
        report["next_signal"] = priorities.rank(conn, findings)["next_signal"]
        return report


def _patterns(conn: sqlite3.Connection, after: int | None = None) -> dict:
    """Count distinct affected turns. Several signals can apply to the same turn."""
    rows = conn.execute(
        "SELECT id, session_tag, state, verdict, errors, repeats, reads, command_failures,"
        " test_failures, test_passes, requests, metered, tokens, elapsed_ms FROM turns WHERE state != 'interrupted'"
        " AND (? IS NULL OR recorded - (elapsed_ms + 999) / 1000 > ?) ORDER BY id DESC", (after, after),
    ).fetchall()
    reviewed = [row for row in rows if row["verdict"] != "unrated"]
    signals = (
        ("operator_corrections", reviewed, lambda row: row["verdict"] in ("needs_correction", "rejected")),
        ("failed_turns", rows, lambda row: row["state"] == "failed"),
        ("repeated_reads", [row for row in rows if row["reads"]], lambda row: row["repeats"] >= 2),
        ("only_nonzero_test_exits", [row for row in rows if row["test_failures"] or row["test_passes"]],
         lambda row: row["test_passes"] == 0),
    )
    findings = []
    for signal, ids in evidence.recurring(conn).items():
        signals += ((signal, rows, lambda row, ids=ids: row["id"] in ids),)
    for signal, eligible, matches in signals:
        affected = [row for row in eligible if matches(row)]
        groups = len({row["session_tag"] for row in affected})
        if len(affected) < _MIN_TURNS or groups < _MIN_GROUPS:
            continue
        findings.append({
            "signal": signal,
            **priorities.measurements(affected),
            "affected_turns": len(affected),
            "eligible_turns": len(eligible),
            "affected_session_groups": groups,
            "operator_outcomes": {
                verdict: sum(row["verdict"] == verdict for row in affected) for verdict in _VERDICTS
            },
            "latest_observation_ids": [row["id"] for row in affected[:5]],
        })
    return {
        "minimum_affected_turns": _MIN_TURNS,
        "minimum_affected_session_groups": _MIN_GROUPS,
        "eligible_turns": len(rows),
        "session_groups": len({row["session_tag"] for row in rows}),
        "reviewed_turns": len(reviewed),
        "error_causes": evidence.totals(conn),
        "findings": findings,
    }


def patterns(home: Path) -> dict:
    with database(home) as conn:
        return _patterns(conn)


def observations(home: Path, number: int | None = None) -> list[dict]:
    if number is not None and not 0 < number < 2**63:
        raise ValueError("Invalid observation number")
    with database(home) as conn:
        return [dict(row) for row in conn.execute(
            "SELECT id, datetime(recorded, 'unixepoch') utc, state, verdict, calls, errors, reads, repeats,"
            " edits, command_failures, test_passes, test_failures, requests, metered, tokens, elapsed_ms,"
            " checks_zero_exit, checks_nonzero_exit, builds_zero_exit, builds_nonzero_exit, axiom_reports,"
            " sorry_checks, proof, timed_responses, api_ms, streamed_samples, first_chunk_ms, cache_samples,"
            " prompt_tokens, cache_read_tokens, positive_usage, coalesce(grade, 'ungraded') check_grade,"
            " CASE WHEN grade IS NOT NULL THEN coalesce(kind, 'test') END check_kind,"
            " pipeline_seen, final_source, hint AS wrapper_status, signal AS test_output FROM turns"
            " LEFT JOIN check_sources ON turns.id = check_sources.turn_id"
            " LEFT JOIN test_output ON turns.id = test_output.turn_id"
            " LEFT JOIN wrapper_status ON turns.id = wrapper_status.turn_id"
            " LEFT JOIN check_grades ON turns.id = check_grades.turn_id"
            " LEFT JOIN check_kinds ON turns.id = check_kinds.turn_id"
            " LEFT JOIN lean_turns ON turns.id = lean_turns.turn_id"
            " LEFT JOIN inference_turns ON turns.id = inference_turns.turn_id"
            " WHERE (? IS NULL OR id = ?) ORDER BY id DESC LIMIT 20", (number, number),
        )]


def rate(home: Path, number: int, verdict: str, *, unrated_only: bool = False) -> dict:
    if verdict not in _VERDICTS or not 0 < number < 2**63:
        raise ValueError("Invalid review")
    with database(home) as conn:
        apply_rating(conn, number, verdict, unrated_only=unrated_only)
    return {"id": number, "verdict": verdict}


def apply_rating(conn: sqlite3.Connection, number: int, verdict: str, *, unrated_only: bool) -> None:
    """Consume any pending prompt and enforce rollback in the same transaction as the review."""
    updated = conn.execute(
        "UPDATE turns SET verdict = ? WHERE id = ? AND (? = 0 OR verdict = 'unrated')",
        (verdict, number, unrated_only),
    )
    if not updated.rowcount:
        if unrated_only:
            raise TrialError("Observation changed or expired. Review the current list again.")
        raise ValueError("Unknown or expired observation")
    conn.execute("DELETE FROM feedback_links WHERE turn_id = ?", (number,))
    rollout.review(conn, number, verdict)


def _skill_tag(conn: sqlite3.Connection, name: str) -> bytes:
    if not isinstance(name, str) or not 1 <= len(name) <= 512:
        raise ValueError("Invalid skill name")
    conn.execute("CREATE TABLE IF NOT EXISTS skill_salt (id INTEGER PRIMARY KEY, salt BLOB NOT NULL)")
    conn.execute("INSERT OR IGNORE INTO skill_salt VALUES (1, randomblob(32))")
    salt = conn.execute("SELECT salt FROM skill_salt WHERE id = 1").fetchone()[0]
    return hashlib.blake2b(name.encode(), key=salt, digest_size=16).digest()


def observe_skill(action: str = "", skill_name: str = "", **kwargs) -> None:
    if action not in ("loaded", "patched", "edited"):
        return
    try:
        with database(get_hermes_home()) as conn:
            tag = _skill_tag(conn, skill_name)
            conn.execute("INSERT INTO skill_events(recorded, tag, patch) VALUES (?, ?, ?)",
                         (int(time.time()), tag, int(action != "loaded")))
            conn.execute("DELETE FROM skill_events WHERE id <= (SELECT max(id) - 10000 FROM skill_events)")
    except (OSError, sqlite3.Error, ValueError) as exc:
        _LOG.warning("Skipped skill observation (%s)", type(exc).__name__)


def _ratio(count: int, total: int) -> float | None:
    return round(count / total, 4) if total else None


def _week(conn: sqlite3.Connection, end: int, tag: bytes | None, *, has_inference: bool = True) -> dict:
    bounds = (end - _WEEK, end)
    row = conn.execute(
        "SELECT count(*) turns, min(recorded) first_turn, max(recorded) last_turn,"
        " total(calls) tool_calls, total(errors) tool_errors, total(reads) reads,"
        " total(repeats) repeated_reads, total(command_failures) nonzero_exits,"
        " total(test_passes) test_runs_zero_exit, total(test_failures) test_runs_nonzero_exit,"
        " total(verdict != 'unrated') reviewed, total(verdict = 'verified') verified"
        " FROM turns WHERE recorded > ? AND recorded <= ?", bounds,
    ).fetchone()
    result = {key: int(row[key]) for key in row.keys() if key not in ("first_turn", "last_turn")}
    skills = conn.execute(
        "SELECT count(*) events, sum(patch) patches, min(recorded) first_event, max(recorded) last_event"
        " FROM skill_events WHERE recorded > ? AND recorded <= ? AND (? IS NULL OR tag = ?)",
        (*bounds, tag, tag),
    ).fetchone()
    activity = None
    if skills["events"]:
        uses = skills["events"] - skills["patches"]
        activity = {**dict(skills), "uses": uses, "patches_per_use": _ratio(skills["patches"], uses)}
    return {
        "after": bounds[0], "through": end, "first_turn": row["first_turn"], "last_turn": row["last_turn"],
        **result,
        "tool_error_rate": _ratio(result["tool_errors"], result["tool_calls"]),
        "repeated_read_rate": _ratio(result["repeated_reads"], result["reads"]),
        "verified_rate": _ratio(result["verified"], result["reviewed"]),
        "skills": activity,
        "lean": lean.report(conn, bounds),
        "inference": inference.report(conn, bounds) if has_inference else None,
    }


def _readiness(home, args):
    with database(home) as conn:
        return inference.readiness(conn, int(time.time()))


def _benchmark(home, args):
    with database(home) as conn:
        result = inference.benchmark(conn, args.pair)
        result["pipeline_pairs"] = _pipeline_pairs(conn, args.pair)
        return result


def _pipeline_pairs(conn: sqlite3.Connection, pairs: list) -> dict:
    """Describe validated matches without changing the benchmark decision."""
    cohorts = {(0, 0): "neither", (0, 1): "candidate_only", (1, 0): "baseline_only", (1, 1): "both"}
    changes = {(0, 0): "neither_verified", (0, 1): "gains", (1, 0): "regressions", (1, 1): "both_verified"}
    report = {name: dict.fromkeys(changes.values(), 0) for name in (*cohorts.values(), "unknown")}
    rows = conn.execute(
        "SELECT id, pipeline_seen, verdict = 'verified' FROM turns LEFT JOIN check_sources ON id = turn_id"
    )
    observations = {number: (seen, verified) for number, seen, verified in rows}
    for _, _, left, right in pairs:
        before, baseline = observations[left]
        after, candidate = observations[right]
        cohort = cohorts.get((before, after), "unknown")
        report[cohort][changes[baseline, candidate]] += 1
    return report


class _Outcomes(TypedDict):
    completed: int
    reviewed: int
    verified: int
    needs_correction: int
    rejected: int
    verified_rate: float | None
    final_grades: dict[str, int]
    ungraded_reasons: dict[str, int]


def _check_outcomes(conn: sqlite3.Connection, end: int) -> dict:
    """Count each completed turn once, including pipelines invalidated by later work."""
    groups: dict[str, _Outcomes] = {
        key: {"completed": 0, "reviewed": 0, "verified": 0, "needs_correction": 0, "rejected": 0,
              "verified_rate": None, "final_grades": {"pipeline": 0, "direct": 0}, "ungraded_reasons": {}}
        for key in ("with_pipeline", "without_pipeline")
    }
    rows = conn.execute(
        "SELECT pipeline_seen, final_source, reason, verdict, count(*) FROM turns"
        " LEFT JOIN check_sources ON id = check_sources.turn_id"
        " LEFT JOIN check_coverage ON id = check_coverage.turn_id"
        " WHERE state = 'completed' AND recorded > ? AND recorded <= ?"
        " GROUP BY pipeline_seen, final_source, reason, verdict", (end - _WEEK, end),
    )
    unknown = 0
    for seen, source, reason, verdict, count in rows:
        if seen is None:
            unknown += count
            continue
        group = groups["with_pipeline" if seen else "without_pipeline"]
        group["completed"] += count
        if source:
            group["final_grades"][source] += count
        elif reason:
            skipped = group["ungraded_reasons"]
            skipped[reason] = skipped.get(reason, 0) + count
        if verdict in ("verified", "needs_correction", "rejected"):
            group["reviewed"] += count
            group[verdict] += count
    for group in groups.values():
        group["verified_rate"] = _ratio(group["verified"], group["reviewed"])
    return {**groups, "unknown": unknown}


def _runner_mentions(conn: sqlite3.Connection, end: int) -> dict[str, int]:
    return dict(conn.execute(
        "SELECT coalesce(detail, 'unmeasured'), count(*) FROM turns"
        " JOIN check_coverage ON turns.id = check_coverage.turn_id"
        " LEFT JOIN runner_mentions ON turns.id = runner_mentions.turn_id"
        " WHERE reason = 'runner_mention_only' AND recorded > ? AND recorded <= ? GROUP BY detail",
        (end - _WEEK, end),
    ))


def _check_coverage(conn: sqlite3.Connection, end: int) -> dict:
    # Presence of a coverage row distinguishes abstention from an older collector.
    rows = conn.execute(
        "SELECT reason, count(*), sum(verdict != 'unrated') FROM turns"
        " JOIN check_coverage ON turns.id = check_coverage.turn_id"
        " WHERE recorded > ? AND recorded <= ? GROUP BY reason", (end - _WEEK, end),
    )
    graded = reviewed = 0
    reasons = {}
    for reason, count, rated in rows:
        if reason is None:
            graded, reviewed = count, rated
        else:
            reasons[reason] = count
    completed = graded + sum(reasons.values())
    return {"completed": completed, "graded": graded, "rate": _ratio(graded, completed),
            "graded_reviewed": reviewed, "ungraded_reasons": reasons}


def _output_summary(conn: sqlite3.Connection, end: int) -> dict:
    row = conn.execute(
        "SELECT count(*) completed, total(signal = 'pass_seen') pass_seen,"
        " total(signal = 'failure_seen') failure_seen, total(signal = 'mixed') mixed,"
        " total(signal != 'none' AND grade IS NULL) additional_ungraded"
        " FROM turns JOIN test_output ON turns.id = test_output.turn_id"
        " LEFT JOIN check_grades ON turns.id = check_grades.turn_id"
        " WHERE recorded > ? AND recorded <= ?", (end - _WEEK, end),
    ).fetchone()
    return {key: int(row[key]) for key in row.keys()}


def _wrapper_summary(conn: sqlite3.Connection, end: int) -> dict:
    row = conn.execute(
        "SELECT count(*) completed, total(hint = 'zero_seen') zero_seen,"
        " total(hint = 'nonzero_seen') nonzero_seen, total(hint = 'mixed') mixed,"
        " total(hint != 'none' AND grade IS NULL) additional_ungraded"
        " FROM turns JOIN wrapper_status ON turns.id = wrapper_status.turn_id"
        " LEFT JOIN check_grades ON turns.id = check_grades.turn_id"
        " WHERE recorded > ? AND recorded <= ?", (end - _WEEK, end),
    ).fetchone()
    return {key: int(row[key]) for key in row.keys()}


def _check_agreement(conn: sqlite3.Connection, end: int) -> dict:
    """Compare two observations of the same completed turn without assigning a verdict."""
    rows = conn.execute(
        "SELECT id, session_tag, grade, coalesce(kind, 'test'), verdict FROM turns"
        " LEFT JOIN check_grades ON id = check_grades.turn_id"
        " LEFT JOIN check_kinds ON id = check_kinds.turn_id"
        " WHERE state = 'completed' AND recorded > ? AND recorded <= ? ORDER BY id DESC",
        (end - _WEEK, end),
    )
    compared = agreements = reviewed_ungraded = graded_unreviewed = neither = 0
    groups = set()
    candidates: dict[str, int] = {}
    by_kind: dict[str, dict[str, dict[str, int]]] = {}
    for number, group, grade, kind, verdict in rows:
        reviewed = verdict in ("verified", "needs_correction", "rejected")
        if grade is None:
            reviewed_ungraded += int(reviewed)
            neither += int(not reviewed)
        elif not reviewed:
            graded_unreviewed += 1
            if verdict == "unrated" and len(candidates) < 5:
                candidates.setdefault(group, number)
        else:
            groups.add(group)
            compared += 1
            agreements += int((grade == "zero_exit") == (verdict == "verified"))
            counts = by_kind.setdefault(kind, {}).setdefault(grade, {})
            counts[verdict] = counts.get(verdict, 0) + 1
    return {
        "compared": compared, "session_groups": len(groups), "agreements": agreements,
        "disagreements": compared - agreements, "rate": _ratio(agreements, compared),
        "reviewed_ungraded": reviewed_ungraded, "graded_unreviewed": graded_unreviewed,
        "neither": neither, "by_kind": by_kind, "review_ids": list(candidates.values()),
    }


def _weekly_report(conn: sqlite3.Connection, end: int, tag: bytes | None) -> dict:
    report = _week(conn, end, tag)
    grades = {"zero_exit": 0, "nonzero_exit": 0, "ungraded": 0}
    grades.update(conn.execute(
        "SELECT coalesce(grade, 'ungraded'), count(*) FROM turns"
        " LEFT JOIN check_grades ON turns.id = check_grades.turn_id"
        " WHERE recorded > ? AND recorded <= ? GROUP BY grade", (end - _WEEK, end),
    ))
    kinds = dict(conn.execute(
        "SELECT coalesce(kind, 'test'), count(*) FROM turns"
        " JOIN check_grades ON turns.id = check_grades.turn_id"
        " LEFT JOIN check_kinds ON turns.id = check_kinds.turn_id"
        " WHERE recorded > ? AND recorded <= ? GROUP BY kind", (end - _WEEK, end),
    ))
    return {**report, "check_kinds": kinds, "check_grades": grades, "check_coverage": _check_coverage(conn, end),
            "runner_mentions": _runner_mentions(conn, end),
            "failure_recurrence": evidence.failure_recurrence(conn, end - _WEEK, end),
            "recovery": recovery.weekly(conn, end - _WEEK, end),
            "skill_selection": evidence.skill_selection(conn, tag, end - _WEEK, end),
            "check_agreement": _check_agreement(conn, end), "check_outcomes": _check_outcomes(conn, end),
            "test_output": _output_summary(conn, end), "wrapper_status": _wrapper_summary(conn, end)}


def _weekly(home: Path, args) -> dict:
    with database(home) as conn:
        end = int(time.time())
        tag = _skill_tag(conn, args.skill) if args.skill is not None else None
        return {"skill_filter": args.skill, "current": _weekly_report(conn, end, tag),
                "revision": evidence.revision(conn, tag, end - 2 * _WEEK, end) if tag else None,
                "previous": _weekly_report(conn, end - _WEEK, tag)}


def setup_parser(parser):
    actions = parser.add_subparsers(dest="improve_action")
    actions.add_parser("status", help="Aggregate coding measurements over up to 30 days")
    actions.add_parser("suggestions", help="Summarize prompt suggestion events in the current agent log")
    actions.add_parser("readiness", help="Find measured coding turns to review or match for a benchmark")
    bench = actions.add_parser("benchmark", help="Compare reviewed turns on matched tasks without model calls")
    bench.add_argument("--matched", action="store_true", required=True,
                       help="Confirm identical task, starting state, model, budget and checks within each pair")
    bench.add_argument("--pair", action="append", type=int, nargs=4, required=True,
                       metavar=("PROJECT", "TASK", "BASELINE", "CANDIDATE"),
                       help="Repeat for at least ten tasks across two projects. Use numeric IDs.")
    weekly = actions.add_parser("weekly", help="Compare the last seven days with the preceding seven")
    weekly.add_argument("--skill", help="Limit skill activity to one exact name. Coding totals stay profile-wide.")
    actions.add_parser("rollouts", help="Show active and retired coding hints")
    actions.add_parser("promote", help="Enable a proven CLI coding hint").add_argument("hypothesis_id")
    actions.add_parser("rollback", help="Stop the selected CLI coding hint").add_argument("hypothesis_id")
    actions.add_parser("cycle", help="Prepare one ranked plan or spend a reserved replay allowance")
    control = actions.add_parser("automation", help="Inspect or manage the scheduled replay allowance",
                                 allow_abbrev=False)
    budget = control.add_mutually_exclusive_group()
    budget.add_argument("--allow-one-replay", action="store_true",
                        help="Authorize one potentially billable replay within 30 days (up to 100 completions)")
    budget.add_argument("--allow-one-recovery", action="store_true",
                        help="Authorize one billable recovery replay on fresh evidence within 30 days (100 completions max)")
    budget.add_argument("--revoke", action="store_true", help="Cancel an unused replay allowance")
    comparison = actions.add_parser("shadow", help="Compare repeated read results on observed coding turns")
    comparison.add_argument("--id", dest="hypothesis_id", help="Only turns after this repeated_reads proposal")
    recent = actions.add_parser("observations", help="Latest 20 coding turns or a specific observation")
    recent.add_argument("--id", dest="number", type=int)
    actions.add_parser("patterns", help="Recurring signals across session groups with supporting turn counts")
    actions.add_parser("priorities", help="Rank recurring signals by impact, frequency and cost")
    plans = actions.add_parser("hypotheses", help="Freeze proposals for recurring patterns and list pending trials")
    plans.add_argument("--top", action="store_true", help="Freeze or retrieve only the highest priority plan")
    actions.add_parser("history", help="Show frozen plans, replay reports and operator outcomes")
    replay = actions.add_parser("replay", help="Test read reuse, tool recovery or command recovery on synthetic projects")
    replay.add_argument("hypothesis_id")
    replay.add_argument("--allow-model-calls", action="store_true", required=True,
                        help="Allow up to 100 potentially billable model completions")
    trial = actions.add_parser("result", help="Finalize a paired comparison in an interactive terminal")
    trial.add_argument("hypothesis_id")
    for field in fields(Trial):
        trial.add_argument("--" + field.name.replace("_", "-"), required=True, type=int)
    review = actions.add_parser("review", help="Choose a measured turn or rate a specific observation")
    review.add_argument("number", type=int, nargs="?")
    review.add_argument("verdict", choices=_VERDICTS, nargs="?")
    proof = actions.add_parser("proof", help="Assess proof completion for one observed Lean turn")
    proof.add_argument("number", type=int)
    proof.add_argument("rating", choices=lean.PROOF_RATINGS)


def _proof(home, args):
    if not sys.stdin.isatty():
        raise SystemExit("Proof review requires an interactive terminal")
    with database(home) as conn:
        return lean.review(conn, args.number, args.rating)


def _record_result(home, args):
    if not sys.stdin.isatty():
        raise SystemExit("Recording a result requires an interactive terminal")
    trial = Trial(**{field.name: getattr(args, field.name) for field in fields(Trial)})
    with database(home) as conn:
        return evaluate(conn, args.hypothesis_id, trial)


def session_review(home: Path, tag: str) -> str:
    """Identify the last recorded coding turn without migrating or pruning the live ledger."""
    empty = "No coding turn recorded for this chat since the plugin started."
    path = home / "experience-ledger" / "turns.sqlite3"
    if path.parent.is_symlink() or path.is_symlink() or not path.is_file():
        return empty
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.1)) as conn:
            conn.execute("PRAGMA trusted_schema=OFF")
            row = conn.execute(
                "SELECT id, datetime(recorded, 'unixepoch'), state, verdict, grade FROM turns"
                " LEFT JOIN check_grades ON id = turn_id"
                " WHERE session_tag = ? AND recorded >= ? ORDER BY id DESC LIMIT 1",
                (tag, int(time.time()) - 30 * 86400),
            ).fetchone()
    except (sqlite3.Error, ValueError):
        return "Coding measurements unavailable. Try again later."
    if not row:
        return empty
    number, utc, state, verdict, grade = row
    if state == "interrupted":
        return "The latest coding turn was interrupted. No review requested."
    if state not in ("completed", "failed", "incomplete") or verdict not in _VERDICTS:
        return "Coding measurements unavailable."
    check = grade if grade in ("zero_exit", "nonzero_exit") else "ungraded"
    summary = f"Latest coding turn {number} | {utc} UTC | {state} | {check} | {verdict}"
    if verdict != "unrated":
        return summary
    return f"{summary}\nReview in a terminal on this host and profile with hermes improve review {number}"


def _review_candidates(home: Path, selected: int | None = None) -> dict[str, sqlite3.Row]:
    candidates = {}
    with database(home) as conn:
        ids = [selected] if selected is not None else inference.readiness(conn, int(time.time()))["recent_unrated_ids"]
        for number in ids:
            row = conn.execute(
                "SELECT datetime(recorded, 'unixepoch') utc, state, edits, errors, kind, grade"
                ", session_tag, calls, reads, repeats, elapsed_ms, requests, command_failures,"
                " test_passes, test_failures, signal, hint"
                " FROM turns LEFT JOIN check_grades ON id = check_grades.turn_id"
                " LEFT JOIN check_kinds ON id = check_kinds.turn_id"
                " LEFT JOIN test_output ON id = test_output.turn_id"
                " LEFT JOIN wrapper_status ON id = wrapper_status.turn_id"
                " WHERE id = ? AND verdict = 'unrated'",
                (number,),
            ).fetchone()
            if row and row["state"] in ("completed", "failed", "incomplete"):
                candidates[str(number)] = row
    return candidates


def _inspect_review(home: Path, key: str, row: sqlite3.Row) -> None:
    with database(home) as conn:
        counts = dict(conn.execute(
            "SELECT cause, hits FROM tool_failures WHERE turn_id = ? LIMIT 16", (int(key),)
        ))
    causes = [f"{cause} ({int(counts[cause])})" for cause in evidence.CAUSES if cause in counts]
    print(f"Turn {key} | Model requests {int(row['requests'])} | Repeat reads {int(row['repeats'])} | "
          f"Nonzero command exits {int(row['command_failures'])}", file=sys.stderr)
    print(f"Direct test exits | {int(row['test_passes'])} zero | {int(row['test_failures'])} nonzero",
          file=sys.stderr)
    if causes:
        print("Tool errors | " + ", ".join(causes), file=sys.stderr)
    for label, field, allowed in (
        ("Test output", "signal", ("pass_seen", "failure_seen", "mixed")),
        ("Wrapper status", "hint", ("zero_seen", "nonzero_seen", "mixed")),
    ):
        if row[field] in allowed:
            print(f"{label} hint | {row[field]}", file=sys.stderr)


def _review_choice(home: Path, candidates: dict[str, sqlite3.Row]) -> list[str]:
    while True:
        print("ID to inspect, ID + verdict (verified, needs_correction, rejected), Enter to cancel > ",
              file=sys.stderr, end="", flush=True)
        try:
            choice = input().split()
        except (EOFError, KeyboardInterrupt):
            return []
        if len(choice) != 1 or choice[0] not in candidates:
            return choice
        _inspect_review(home, choice[0], candidates[choice[0]])


def _single_choice(home: Path, key: str, row: sqlite3.Row) -> list[str]:
    _inspect_review(home, key, row)
    print("Verdict (verified, needs_correction, rejected), Enter to cancel > ",
          file=sys.stderr, end="", flush=True)
    try:
        verdict = input().strip()
    except (EOFError, KeyboardInterrupt):
        return []
    if verdict and verdict not in ("verified", "needs_correction", "rejected"):
        raise SystemExit("Enter just the verdict. No change made.")
    return [key, verdict] if verdict else []


def _guided_review(home: Path, selected: int | None = None) -> dict:
    if not sys.stderr.isatty():
        raise SystemExit("Review requires a visible interactive prompt")
    if selected is not None and not 0 < selected < 2**63:
        raise SystemExit("Invalid observation number.")
    candidates = _review_candidates(home, selected)
    if not candidates:
        if selected is not None:
            return {"state": "empty", "message": "Turn unavailable, interrupted or already reviewed."}
        return {"state": "empty", "message": "No measured turns awaiting review."}

    # Do not hold a ledger transaction while the operator checks the work.
    groups = {}
    print("Session letters apply only to this list.", file=sys.stderr)
    print("    ID S Recorded (UTC)       State       Time Calls Reads Edits Errors Check", file=sys.stderr)
    for key, row in candidates.items():
        group = groups.setdefault(row["session_tag"], chr(ord("A") + len(groups)))
        check = "ungraded"
        if row["grade"] in ("zero_exit", "nonzero_exit"):
            kind = row["kind"] if row["kind"] in ("build", "lint", "typecheck", "compile") else "test"
            check = f"{kind} {row['grade']}"
        print(f"{key:>6} {group} {row['utc']} {row['state']:<10} {int(row['elapsed_ms']) // 1000:>4}s "
              f"{int(row['calls']):>5} {int(row['reads']):>5} {int(row['edits']):>5} "
              f"{int(row['errors']):>6} {check}", file=sys.stderr)
    print("Only rate work you recognize and have checked. A correction or rejection can stop a rollout.",
          file=sys.stderr)
    choice = (_review_choice(home, candidates) if selected is None else
              _single_choice(home, str(selected), candidates[str(selected)]))
    if not choice:
        return {"state": "cancelled"}
    if len(choice) != 2 or choice[0] not in candidates or choice[1] not in _VERDICTS or choice[1] == "unrated":
        raise SystemExit("Use a displayed ID and verdict. No change made.")
    key, verdict = choice
    if verdict == "verified" and candidates[key]["state"] != "completed":
        raise SystemExit("Only completed turns can be verified here.")
    return rate(home, int(key), verdict, unrated_only=True)


def _review(home, args):
    if not sys.stdin.isatty():
        raise SystemExit("Review requires an interactive terminal")
    if args.verdict is None:
        return _guided_review(home, args.number)
    return rate(home, args.number, args.verdict)


def _shadow(home, args):
    with database(home) as conn:
        key = args.hypothesis_id
        if key is None:
            return shadow.report(conn)
        proposal = next((item for item in history(conn) if item["id"] == key), None)
        if not proposal or proposal["plan"]["signal"] != "repeated_reads":
            raise TrialError("Expected a repeated_reads hypothesis")
        return {
            "id": key,
            "synthetic_replay": replays(conn).get(key),
            "shadow": shadow.report(conn, proposal["proposed"]),
        }


def _history(home, args):
    with database(home) as conn:
        return {"hypotheses": history(conn), "replays": replays(conn)}


def _priorities(home, args):
    with database(home) as conn:
        return priorities.rank(conn, _patterns(conn))


def _hypotheses(home, args):
    with database(home) as conn:
        patterns = _patterns(conn)
        if not args.top:
            return propose(conn, patterns["findings"])
        queue = priorities.rank(conn, patterns)
        top = queue["ranked"][:1]
        if not top:
            return {"created": [], "pending": [], "suppressed": []}
        result = propose(conn, top)
        key, _ = plan_identity(top[0]["signal"])
        result["pending"] = [plan for plan in result["pending"] if plan["id"] == key]
        return result


def _automation(home, args):
    with database(home) as conn:
        if args.allow_one_replay or args.allow_one_recovery or args.revoke:
            if not sys.stdin.isatty():
                raise TrialError("Changing the replay allowance requires an interactive terminal")
            return automation.configure(conn, args.allow_one_replay, recovery=args.allow_one_recovery)
        return automation.status(conn)


def _rollout(home, args):
    if args.improve_action != "rollouts" and not sys.stdin.isatty():
        raise TrialError("Changing a rollout requires an interactive terminal")
    with database(home) as conn:
        return rollout.control(conn, args.improve_action, getattr(args, "hypothesis_id", None))


_ACTIONS = {
    "promote": _rollout,
    "rollback": _rollout,
    "rollouts": _rollout,
    "automation": _automation,
    "review": _review,
    "proof": _proof,
    "result": _record_result,
    "history": _history,
    "shadow": _shadow,
    "hypotheses": _hypotheses,
    "priorities": _priorities,
    "observations": lambda home, args: observations(home, args.number),
    "patterns": lambda home, args: patterns(home),
    "status": lambda home, args: status(home),
    "suggestions": lambda home, args: suggestions.report(home),
    "weekly": _weekly,
    "benchmark": _benchmark,
    "readiness": _readiness,
}


def _replay(home, args, ctx):
    scheduled = args.improve_action == "cycle"
    if not scheduled and (not args.allow_model_calls or not sys.stdin.isatty() or ctx is None):
        raise TrialError("Replay requires an interactive terminal and explicit model access")
    with database(home) as conn:
        if scheduled:
            budget = automation.status(conn)
            if automation.reconcile(conn, budget):
                return automation.status(conn)
            after = budget["evidence_after"]
            queue = priorities.rank(conn, _patterns(conn, after))
            key = automation.select_recovery(conn, queue) if after is not None else automation.select(conn, queue)
            if key is None:
                return automation.status(conn)
        else:
            key = args.hypothesis_id
        plan, started = automation.reserve(conn, key, scheduled=scheduled)
    # Commit the reservation before any remote work. A crash never restores credit.
    try:
        complete = automation.bounded(ctx.llm.complete)
        report = run_suite(complete, plan)
        with database(home) as conn:
            automation.finish(conn, key, started, report["state"] if scheduled else None)
            return record_replay(conn, key, report)
    except (TrialError, OSError, sqlite3.Error, ValueError) as exc:
        with database(home) as conn:
            automation.finish(conn, key, started, "failed" if scheduled else None, reason=automation.classify(exc))
        raise


def run_command(args, ctx=None):
    try:
        home = get_hermes_home()
        if args.improve_action in ("replay", "cycle"):
            result = _replay(home, args, ctx)
        else:
            result = _ACTIONS[args.improve_action or "status"](home, args)
    except TrialError as exc:
        raise SystemExit(str(exc)) from None
    except (OSError, sqlite3.Error, ValueError) as exc:
        raise SystemExit(f"Unable to process ledger request ({type(exc).__name__})") from None
    print(json.dumps(result, indent=2))
