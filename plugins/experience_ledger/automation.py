"""One scheduled decision per invocation. No background work inside chat sessions."""

import hashlib
import sqlite3
import time

from . import shadow
from .evidence import RECOVERY_CAUSES
from .hypotheses import _SUITES, TrialError, history, plan_identity, propose, replay_plan

_VALID_SECONDS = 30 * 86400


def _recovery_key() -> str:
    plans = [plan_identity(s)[0] + ":" + _SUITES[s] for s in sorted(RECOVERY_CAUSES)]
    return hashlib.sha256("|".join(plans).encode()).hexdigest()


def _ensure(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS automation (singleton INTEGER PRIMARY KEY CHECK(singleton = 1),"
        " permit TEXT, issued INTEGER, checked INTEGER, decision TEXT, selected TEXT,"
        " attempted INTEGER, outcome TEXT)"
    )
    conn.execute("INSERT OR IGNORE INTO automation(singleton) VALUES (1)")


def status(conn: sqlite3.Connection) -> dict:
    _ensure(conn)
    row = conn.execute("SELECT * FROM automation WHERE singleton = 1").fetchone()
    issued = row["issued"]
    scope = {plan_identity("repeated_reads")[0]: "reads", _recovery_key(): "recovery"}.get(row["permit"])
    allowed = scope is not None and isinstance(issued, int) and 0 <= time.time() - issued < _VALID_SECONDS
    return {
        "scope": scope if allowed else None,
        "evidence_after": issued if allowed and scope == "recovery" else None,
        "replays_remaining": int(allowed),
        "expires_at": issued + _VALID_SECONDS if allowed else None,
        "last_check": row["checked"], "decision": row["decision"], "selected": row["selected"],
        "last_attempt": row["attempted"], "outcome": row["outcome"],
    }


def configure(conn: sqlite3.Connection, enable: bool, *, recovery: bool = False) -> dict:
    _ensure(conn)
    key = plan_identity("repeated_reads")[0] if enable else None
    if recovery:
        key = _recovery_key()
        enable = True
    conn.execute("UPDATE automation SET permit = ?, issued = ?", (key, int(time.time()) if enable else None))
    return status(conn)


def _decision(conn: sqlite3.Connection, decision: str, key: str | None = None) -> None:
    conn.execute("UPDATE automation SET checked = ?, decision = ?, selected = ?", (int(time.time()), decision, key))


def _claim(conn: sqlite3.Connection, key: str) -> str:
    conn.execute("UPDATE automation SET permit = NULL, issued = NULL, attempted = ?, outcome = 'reserved'",
                 (int(time.time()),))
    _decision(conn, "replay", key)
    return key


def select_recovery(conn: sqlite3.Connection, queue: dict) -> str | None:
    """The caller ranks only turns begun after the grant in this write transaction."""
    if status(conn)["scope"] != "recovery":
        return None
    for item in queue["ranked"]:
        if item["signal"] not in RECOVERY_CAUSES or item.get("synthetic_replay"):
            continue
        key, _ = plan_identity(item["signal"])
        if item["plan_state"] == "new":
            propose(conn, [item])
        return _claim(conn, key)
    _decision(conn, "awaiting_fresh_evidence")
    return None


def select(conn: sqlite3.Connection, queue: dict) -> str | None:
    """Freeze one new plan or claim an eligible replay in the caller's write transaction."""
    budget = status(conn)
    proposed = {item["id"]: item["proposed"] for item in history(conn)}
    waiting = None
    for item in queue["ranked"]:
        key, _ = plan_identity(item["signal"])
        if item["plan_state"] == "new":
            propose(conn, [item])
            _decision(conn, "prepared", key)
            return None
        if item["signal"] != "repeated_reads" or item.get("synthetic_replay"):
            continue
        evidence = shadow.report(conn, proposed[key])
        if (evidence["reduced_turns"] < queue["minimum_affected_turns"]
                or evidence["reduced_session_groups"] < queue["minimum_affected_session_groups"]
                or evidence["different_results"] or evidence["unverified_results"]):
            waiting = ("awaiting_fresh_evidence", key)
            continue
        if budget["scope"] != "reads":
            waiting = ("awaiting_budget", key)
            continue
        return _claim(conn, key)
    if waiting:
        _decision(conn, *waiting)
    else:
        _decision(conn, "no_eligible_work")
    return None


def reserve(conn: sqlite3.Connection, key: str) -> tuple[dict, int]:
    plan = replay_plan(conn, key)
    conn.execute("CREATE TABLE IF NOT EXISTS replay_lock (id TEXT PRIMARY KEY, started INTEGER)")
    started = time.time_ns()
    conn.execute("DELETE FROM replay_lock WHERE started < ?", (started - 3600 * 10**9,))
    if not conn.execute("INSERT OR IGNORE INTO replay_lock VALUES (?, ?)", (key, started)).rowcount:
        raise TrialError("Replay already running")
    return plan, started


def finish(conn: sqlite3.Connection, key: str, started: int, outcome: str | None) -> None:
    if not conn.execute("DELETE FROM replay_lock WHERE id = ? AND started = ?", (key, started)).rowcount:
        raise TrialError("Replay reservation expired")
    if outcome is not None:
        conn.execute("UPDATE automation SET outcome = ?", (outcome,))


def bounded(complete):
    """Keep the single-use allowance bounded even if the suite grows."""
    remaining = 100

    def call(messages, **options):
        nonlocal remaining
        if remaining <= 0 or not 1 <= options.get("max_tokens", 0) <= 64:
            raise TrialError("Scheduled replay budget exhausted")
        remaining -= 1
        return complete(messages, **options)

    return call
