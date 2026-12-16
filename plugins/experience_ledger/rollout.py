"""Profile-local, operator-approved coding hints and their rollback checks."""

import json
import re
import sqlite3
import time

from .hypotheses import Trial, TrialError, _score, _SUITES, history, plan_identity, replays

_CODING = re.compile(
    r"\b(?:codebase|repository|repo|refactor|debug|pytest|compiler|code review|unit tests?)\b"
    r"|\.(?:py|js|jsx|ts|tsx|rs|go|cpp|java)\b", re.IGNORECASE,
)
_WINDOW = 10
_LIFETIME = 30 * 86400


def eligible(message: object) -> bool:
    return isinstance(message, str) and bool(_CODING.search(message[:4096]))


def _ensure(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS rollouts (id TEXT PRIMARY KEY, started INTEGER NOT NULL,"
        " stopped INTEGER, reason TEXT)"
    )
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS single_rollout ON rollouts ((1)) WHERE stopped IS NULL"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS exposures (turn_id INTEGER PRIMARY KEY REFERENCES turns(id) ON DELETE CASCADE,"
        " rollout_id TEXT NOT NULL REFERENCES rollouts(id))"
    )
    now = int(time.time())
    conn.execute(
        "UPDATE rollouts SET stopped = ?, reason = 'expired' WHERE stopped IS NULL AND (started <= ? OR started > ?)",
        (now, now - _LIFETIME, now),
    )


def _evidence(conn: sqlite3.Connection, key: str) -> tuple[dict, Trial]:
    # Never interpolate database or model text into a session. Only the current
    # compiled intervention and criteria may match a frozen plan.
    signal = next((s for s in _SUITES if plan_identity(s)[0] == key), None)
    if signal is None:
        raise TrialError("Unsupported or superseded plan")
    plan = json.loads(plan_identity(signal)[1])
    entry = next((h for h in history(conn) if h["id"] == key), None)
    replay = replays(conn).get(key)
    if not entry or entry["plan"] != plan or entry["state"] != "passed":
        raise TrialError("Requires a passing real-project trial on the current plan")
    if not isinstance(replay, dict) or replay.get("suite") != _SUITES[signal] or replay.get("state") != "passed":
        raise TrialError("Requires a passing synthetic replay on the current suite")
    synthetic = _validate(plan, "synthetic", replay)
    before, after = replay.get("baseline_correct"), replay.get("candidate_correct")
    if type(before) is not int or type(after) is not int or not 0 < before <= after <= synthetic.pairs:
        raise TrialError("Invalid replay correctness counts")
    return plan, _validate(plan, "operator", entry["result"])


def _validate(plan: dict, source: str, result: dict) -> Trial:
    if not isinstance(result, dict) or result.get("source") != source or result.get("reasons") != []:
        raise TrialError("Invalid trial evidence")
    try:
        trial = Trial(**result["counts"])
    except (KeyError, TypeError):
        raise TrialError("Invalid trial counts") from None
    if _score(plan["criteria"], trial):
        raise TrialError("Trial no longer meets the frozen criteria")
    return trial


def _stop(conn: sqlite3.Connection, key: str, reason: str) -> bool:
    return bool(conn.execute(
        "UPDATE rollouts SET stopped = ?, reason = ? WHERE id = ? AND stopped IS NULL",
        (int(time.time()), reason, key),
    ).rowcount)


def _active(conn: sqlite3.Connection) -> tuple[str, dict, Trial] | None:
    _ensure(conn)
    row = conn.execute("SELECT id FROM rollouts WHERE stopped IS NULL").fetchone()
    if not row:
        return None
    key = row["id"]
    try:
        plan, trial = _evidence(conn, key)
    except (ValueError, RecursionError):
        _stop(conn, key, "invalid_evidence")
        return None
    return key, plan, trial


def control(conn: sqlite3.Connection, action: str, key: str | None) -> dict:
    active = _active(conn)
    if action != "rollouts" and not key:
        raise TrialError("Missing hypothesis ID")
    if action == "promote" and key:
        if active:
            raise TrialError("Roll back the active plan first")
        _evidence(conn, key)
        if not conn.execute("INSERT OR IGNORE INTO rollouts(id, started) VALUES (?, ?)", (key, int(time.time()))).rowcount:
            raise TrialError("This plan has already been retired")
    elif action == "rollback" and key:
        if not _stop(conn, key, "operator"):
            raise TrialError("No matching active rollout")
    rows = conn.execute(
        "SELECT r.id, r.started, r.stopped, r.reason, count(e.turn_id) AS retained_turns, "
        "max(e.turn_id) AS latest_observation_id "
        "FROM rollouts r LEFT JOIN exposures e ON e.rollout_id = r.id GROUP BY r.id ORDER BY r.rowid DESC"
    )
    return {"rollouts": [dict(row) for row in rows]}


def hint(conn: sqlite3.Connection) -> tuple[str, str] | None:
    active = _active(conn)
    if not active:
        return None
    key, plan, _ = active
    return key, "Optional coding guidance for this turn only. " + plan["intervention"]


def observe(conn: sqlite3.Connection, key: str, number: int, state: str) -> None:
    active = _active(conn)
    if not active or key != active[0] or state == "interrupted":
        return
    _, plan, trial = active
    conn.execute("INSERT INTO exposures VALUES (?, ?)", (number, key))
    if state == "failed":
        _stop(conn, key, "failed_turn")
        return
    signal = plan["signal"]
    metric = {"multiple_tool_errors": "errors", "multiple_nonzero_exits": "command_failures",
              "repeated_reads": "repeats"}.get(signal, "hits")
    cause = {"approval_required": "approval", "tool_timeout": "timeout", "stale_write": "stale_write"}.get(signal)
    rows = conn.execute(
        "SELECT errors, command_failures, repeats, coalesce(hits, 0) hits FROM turns "
        "JOIN exposures ON turns.id = exposures.turn_id "
        "LEFT JOIN tool_failures f ON f.turn_id = turns.id AND f.cause = ? "
        "WHERE rollout_id = ? AND (? != 'repeats' OR reads > 0) ORDER BY turns.id DESC LIMIT ?",
        (cause, key, metric, _WINDOW),
    ).fetchall()
    if len(rows) == _WINDOW and sum(row[metric] >= 2 for row in rows) * trial.pairs > trial.baseline_hits * _WINDOW:
        _stop(conn, key, "above_baseline")


def review(conn: sqlite3.Connection, number: int, verdict: str) -> None:
    if verdict in ("rejected", "needs_correction"):
        _ensure(conn)
        row = conn.execute("SELECT rollout_id FROM exposures WHERE turn_id = ?", (number,)).fetchone()
        if row:
            _stop(conn, row["rollout_id"], verdict)
