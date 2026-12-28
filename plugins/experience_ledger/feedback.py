"""Match a local terminal submission to one recent, measured coding observation."""

from __future__ import annotations

import hashlib
import logging
import re
import secrets
import sqlite3
import time
from pathlib import Path
from typing import NamedTuple

from . import ledger

_LOG = logging.getLogger(__name__)
_CHOICES = {"1": "verified", "2": "needs_correction", "3": "rejected"}


class Link(NamedTuple):
    began: float
    nonce: bytes
    proof: bytes


def _proof(session_id: str, nonce: bytes) -> bytes:
    return hashlib.blake2b(session_id.encode(), key=nonce, digest_size=16).digest()


def link(session_id: str) -> Link | None:
    # The gateway and CLI have independent session salts. A fresh key per
    # observation allows a short lookup without creating a stable session tag.
    if not isinstance(session_id, str) or not 0 < len(session_id) <= 512:
        return None
    nonce = secrets.token_bytes(32)
    return Link(time.time(), nonce, _proof(session_id, nonce))


def _match(conn: sqlite3.Connection, session_id: str, started: float, now: float) -> sqlite3.Row | None:
    rows = conn.execute(
        "SELECT turn_id, nonce, proof, challenge, session_tag FROM feedback_links"
        " JOIN turns ON id = turn_id WHERE began >= ? AND finished >= began"
        " AND finished > ? AND finished <= ? AND state = 'completed' AND verdict = 'unrated'"
        " ORDER BY turn_id DESC LIMIT 128", (started, now - ledger.FEEDBACK_TTL, now),
    )
    return next((r for r in rows if secrets.compare_digest(_proof(session_id, r["nonce"]), r["proof"])), None)


def _challenge(token: str, started: float) -> bytes:
    return hashlib.blake2b(float(started).hex().encode(), key=bytes.fromhex(token), digest_size=16).digest()


def _offer(conn: sqlite3.Connection, row: sqlite3.Row, started: float, now: float) -> dict | None:
    if row["challenge"] is not None:
        return None
    # database() already holds the write transaction. Charge the budget at
    # offer time so an unanswered prompt cannot turn into a nag loop.
    count, recent = conn.execute(
        "SELECT count(*), max(offered) FROM feedback_offers WHERE offered > ?", (now - 86400,)
    ).fetchone()
    if count >= 3 or (recent is not None and recent > now - 3600):
        return None
    if not conn.execute("INSERT OR IGNORE INTO feedback_offers VALUES (?, ?)", (row["session_tag"], now)).rowcount:
        return None
    token = secrets.token_hex(16)
    conn.execute("UPDATE feedback_links SET challenge = ? WHERE turn_id = ?",
                 (_challenge(token, started), row["turn_id"]))
    return {"token": token, "number": row["turn_id"]}


def _valid(session_id: object, started: object, choice: object, token: object) -> bool:
    if not isinstance(session_id, str) or not 0 < len(session_id) <= 512:
        return False
    if not isinstance(started, (int, float)) or isinstance(started, bool) or not 0 < started < 10**11:
        return False
    if not isinstance(choice, str) or not isinstance(token, str):
        return False
    if not choice:
        return not token
    return choice in _CHOICES and re.fullmatch("[a-f0-9]{32}", token) is not None


def respond(home: Path, session_id: str, started_at: float, choice: str, token: str) -> dict | None:
    """Called only by the local CLI hook. No session contents or free-form votes."""
    declined = None if choice == "" else {"accepted": False}
    if not _valid(session_id, started_at, choice, token):
        return declined
    try:
        if not (home / "experience-ledger" / "turns.sqlite3").is_file():
            return declined
        with ledger.database(home) as conn:
            now, started = time.time(), float(started_at)
            row = _match(conn, session_id, started, now)
            if row is None:
                return declined
            if not choice:
                return _offer(conn, row, started, now)
            if not row["challenge"] or not secrets.compare_digest(row["challenge"], _challenge(token, started)):
                return declined
            ledger.apply_rating(conn, row["turn_id"], _CHOICES[choice], unrated_only=True)
        return {"accepted": True}
    except (sqlite3.Error, OSError, OverflowError, TypeError, ValueError) as exc:
        _LOG.debug("Skipped local coding feedback (%s)", type(exc).__name__)
        return declined
