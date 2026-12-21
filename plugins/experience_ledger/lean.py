"""Count foreground Lean outcomes without retaining commands, declarations or diagnostics."""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass

from .hypotheses import TrialError

PROOF_RATINGS = ("complete", "incomplete", "unrated")
_CHECK = re.compile(r"(?:lake env )?lean(?: -j[0-9]+)? [\w./][\w./-]*[.]lean")
_BUILD = re.compile(r"lake build(?: [\w.+@][\w.:/+@-]*)*")
_CD = re.compile(r'cd (?:[\w./~-]+|"\$[A-Za-z_][A-Za-z_0-9]*") && ')
_OUTPUT_FILTER = re.compile(r"(?:head|tail) (?:-n )?-?[0-9]+")
_AXIOMS = re.compile(r"'[^\r\n]{1,512}' (?:does not depend on any axioms|depends on axioms: \[([^\[\]]+)\])")


@dataclass
class LeanCounts:
    checks_zero_exit: int = 0
    checks_nonzero_exit: int = 0
    builds_zero_exit: int = 0
    builds_nonzero_exit: int = 0
    axiom_reports: int = 0
    sorry_checks: int = 0
    checks_unknown_exit: int = 0
    builds_unknown_exit: int = 0

    def observe(self, command: str, code: int, output: object) -> str | None:
        prefix = _CD.match(command)
        if prefix:
            command = command[prefix.end():]
        invocation, pipe, output_filter = command.partition(" | ")
        command = invocation.removesuffix(" 2>&1")
        if pipe and not _OUTPUT_FILTER.fullmatch(output_filter):
            return None
        # A failed cd can short-circuit the invocation. A filter returns its own status.
        if pipe or (prefix and code):
            self.checks_unknown_exit += int(bool(_CHECK.fullmatch(command)))
            self.builds_unknown_exit += int(bool(_BUILD.fullmatch(command)))
            return None
        if _BUILD.fullmatch(command):
            self.builds_zero_exit += int(code == 0)
            self.builds_nonzero_exit += int(code != 0)
            return "build"
        if not _CHECK.fullmatch(command):
            return None
        self.checks_zero_exit += int(code == 0)
        self.checks_nonzero_exit += int(code != 0)
        if code or not isinstance(output, str) or len(output) > 131072:
            return "typecheck"
        # Build logs can replay cached output. Only inspect direct checks.
        sorry = "warning: declaration uses `sorry`" in output
        for line in output.splitlines():
            if match := _AXIOMS.fullmatch(line):
                self.axiom_reports += 1
                if match[1] and any(item.strip() == "sorryAx" for item in match[1].split(",")):
                    sorry = True
        self.sorry_checks += int(sorry)
        return "typecheck"

    def save(self, conn: sqlite3.Connection, number: int) -> None:
        if self.checks_unknown_exit or self.builds_unknown_exit:
            conn.execute(
                "INSERT INTO lean_wrappers (turn_id, checks_unknown_exit, builds_unknown_exit) VALUES (?, ?, ?)",
                (number, self.checks_unknown_exit, self.builds_unknown_exit),
            )
        if self.checks_zero_exit or self.checks_nonzero_exit or self.builds_zero_exit or self.builds_nonzero_exit:
            conn.execute(
                "INSERT INTO lean_turns (turn_id, checks_zero_exit, checks_nonzero_exit, builds_zero_exit,"
                " builds_nonzero_exit, axiom_reports, sorry_checks) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (number, self.checks_zero_exit, self.checks_nonzero_exit, self.builds_zero_exit,
                 self.builds_nonzero_exit, self.axiom_reports, self.sorry_checks),
            )


def ensure_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS lean_wrappers ("
        "turn_id INTEGER PRIMARY KEY REFERENCES turns(id) ON DELETE CASCADE,"
        "checks_unknown_exit INTEGER NOT NULL, builds_unknown_exit INTEGER NOT NULL)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS lean_turns ("
        "turn_id INTEGER PRIMARY KEY REFERENCES turns(id) ON DELETE CASCADE,"
        "checks_zero_exit INTEGER NOT NULL, checks_nonzero_exit INTEGER NOT NULL,"
        "builds_zero_exit INTEGER NOT NULL, builds_nonzero_exit INTEGER NOT NULL,"
        "axiom_reports INTEGER NOT NULL, sorry_checks INTEGER NOT NULL,"
        "proof TEXT NOT NULL DEFAULT 'unrated')"
    )


def review(conn: sqlite3.Connection, number: int, rating: str) -> dict:
    if rating not in PROOF_RATINGS or not 0 < number < 2**63:
        raise TrialError("Invalid Lean review")
    if not conn.execute("UPDATE lean_turns SET proof = ? WHERE turn_id = ?", (rating, number)).rowcount:
        raise TrialError("Expected a retained Lean observation")
    return {"id": number, "proof": rating}


def report(conn: sqlite3.Connection, bounds: tuple[int, int]) -> dict | None:
    row = conn.execute(
        "SELECT count(*) turns, sum(checks_zero_exit) checks_zero_exit, sum(checks_nonzero_exit) checks_nonzero_exit,"
        " sum(builds_zero_exit) builds_zero_exit, sum(builds_nonzero_exit) builds_nonzero_exit,"
        " sum(axiom_reports) axiom_reports, sum(sorry_checks) sorry_checks,"
        " sum(proof = 'complete') proof_complete, sum(proof = 'incomplete') proof_incomplete"
        " FROM turns JOIN lean_turns ON turns.id = lean_turns.turn_id"
        " WHERE recorded > ? AND recorded <= ?", bounds,
    ).fetchone()
    # Read-only attention reports may run before the first write after an upgrade.
    checks = builds = 0
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='lean_wrappers'").fetchone():
        checks, builds = conn.execute(
            "SELECT coalesce(sum(checks_unknown_exit), 0), coalesce(sum(builds_unknown_exit), 0)"
            " FROM turns JOIN lean_wrappers ON turns.id = lean_wrappers.turn_id"
            " WHERE recorded > ? AND recorded <= ?", bounds,
        ).fetchone()
    if not (row["turns"] or checks or builds):
        return None
    counts = {name: row[name] or 0 for name in row.keys()}
    reviewed = counts["proof_complete"] + counts["proof_incomplete"]
    return {**counts, "checks_unknown_exit": checks, "builds_unknown_exit": builds,
            "proof_completion_rate": round(counts["proof_complete"] / reviewed, 4) if reviewed else None}
