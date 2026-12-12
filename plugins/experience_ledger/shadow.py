"""Measure read reuse opportunities without substituting any tool result."""

import hashlib
import json
import sqlite3
from dataclasses import dataclass, field


def _fingerprint(result: object) -> bytes | None:
    """Compare the whole returned envelope, including warnings and pagination."""
    if not isinstance(result, str) or not 0 < len(result) <= 131072:
        return None
    try:
        data = json.loads(result)
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or data.get("error"):
        return None
    if data.get("status") == "unchanged" and data.get("dedup") is True and data.get("content_returned") is False:
        return b""
    if not isinstance(data.get("content"), str) or not data["content"]:
        return None
    return hashlib.blake2b(result.encode("utf-8", "surrogatepass"), digest_size=32).digest()


@dataclass
class ReadShadow:
    # Key and value fingerprints live only in the active turn.
    previous: dict[bytes, tuple[int, bytes]] = field(default_factory=dict)
    identical: int = 0
    different: int = 0
    deduplicated: int = 0
    unverified: int = 0

    def observe(self, window: bytes, request: int, result: object) -> None:
        prior = self.previous.get(window)
        # Calls emitted together cannot have used one another's output.
        predicted = prior is not None and prior[0] < request
        digest = _fingerprint(result)
        if digest == b"":
            self.deduplicated += 1
        elif digest is None:
            self.unverified += int(predicted)
            self.previous.pop(window, None)
        elif request:
            if prior is not None and predicted:
                self.identical += int(prior[1] == digest)
                self.different += int(prior[1] != digest)
            self.previous[window] = (request, digest)

    def save(self, conn: sqlite3.Connection, number: int) -> None:
        conn.execute(
            "INSERT INTO read_shadow (turn_id, identical, different, deduplicated, unverified) VALUES (?,?,?,?,?)",
            (number, self.identical, self.different, self.deduplicated, self.unverified),
        )


def ensure_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS read_shadow ("
        "turn_id INTEGER PRIMARY KEY REFERENCES turns(id) ON DELETE CASCADE,"
        "identical INTEGER NOT NULL, different INTEGER NOT NULL,"
        "deduplicated INTEGER NOT NULL, unverified INTEGER NOT NULL)"
    )


def report(conn: sqlite3.Connection, after: int = 0) -> dict:
    # Completion and proposal timestamps have only second precision. Exclude
    # ambiguous turns even if they finished just after the proposal was frozen.
    rows = conn.execute(
        "SELECT id, session_tag, reads, repeats, verdict, identical, different, deduplicated, unverified "
        "FROM turns JOIN read_shadow ON turns.id = read_shadow.turn_id "
        "WHERE state != 'interrupted' AND reads > 0 AND recorded * 1000 - elapsed_ms > ? ORDER BY id DESC",
        ((after + 1) * 1000,),
    ).fetchall()
    risky = [row for row in rows if row["different"] or row["unverified"]]
    matches = [row for row in rows if row["identical"]]
    reduced = [row for row in matches if row["repeats"] >= 2 > row["repeats"] - row["identical"]]
    return {
        "mode": "observation_only",
        "eligible_turns": len(rows),
        "session_groups": len({row["session_tag"] for row in rows}),
        "reads": sum(row["reads"] for row in rows),
        "already_deduplicated": sum(row["deduplicated"] for row in rows),
        "identical_results": sum(row["identical"] for row in rows),
        "different_results": sum(row["different"] for row in rows),
        "unverified_results": sum(row["unverified"] for row in rows),
        "observed_repeat_turns": sum(row["repeats"] >= 2 for row in rows),
        "best_case_repeat_turns": sum(row["repeats"] - row["identical"] >= 2 for row in rows),
        "reduced_turns": len(reduced),
        "reduced_session_groups": len({row["session_tag"] for row in reduced}),
        "matching_turns": len(matches),
        "matching_session_groups": len({row["session_tag"] for row in matches}),
        "operator_verified_matching_turns": sum(row["verdict"] == "verified" for row in matches),
        "latest_match_ids": [row["id"] for row in matches[:5]],
        "latest_risk_ids": [row["id"] for row in risky[:5]],
    }
