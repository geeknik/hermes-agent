"""Time real ledger opens on disposable, synthetic profiles. Run with python -m evals.ledger_retention."""

import json
import shutil
import sqlite3
import statistics
import tempfile
import time
from pathlib import Path

from plugins.experience_ledger import ledger


def _seed(home: Path, turns: int, links: int, expired: int) -> Path:
    now = int(time.time())
    with ledger.database(home) as conn:
        conn.executemany(
            "INSERT INTO turns (id, recorded, session_tag, state, elapsed_ms, calls, errors,"
            " reads, repeats, edits, command_failures, test_passes, test_failures, requests,"
            " metered, tokens, tool_ms) VALUES (?, ?, 'group', 'completed', 1, 1, 0, 1, 0, 0, 0, 0, 0, 1, 1, 1, 1)",
            ((n, now - 31 * 86400 if n <= expired else now) for n in range(1, turns + 1)),
        )
        conn.execute("INSERT INTO skill_selection SELECT id, 0 FROM turns")
        # Old turns can still exist after their 14-day skill links have expired.
        recent = turns - expired
        conn.executemany(
            "INSERT INTO skill_turns VALUES (?, ?)",
            ((expired + 1 + i % recent, (i // recent).to_bytes(16, 'big')) for i in range(links)),
        )
    return home / "experience-ledger" / "turns.sqlite3"


def measure(turns: int, links: int, expired: int) -> dict:
    with tempfile.TemporaryDirectory(prefix="ledger-retention-") as root:
        home = Path(root)
        path = _seed(home, turns, links, expired)
        copy = home / "seed.sqlite3"
        path.rename(copy)
        times = []
        for _ in range(5):
            shutil.copyfile(copy, path)
            start = time.perf_counter_ns()
            with ledger.database(home):
                pass
            times.append((time.perf_counter_ns() - start) / 1_000_000)
        with ledger.database(home) as conn:
            counts = conn.execute(
                "SELECT count(*), (SELECT count(*) FROM skill_selection),"
                " (SELECT count(*) FROM skill_turns) FROM turns"
            ).fetchone()
            if tuple(counts) != (turns - expired, turns - expired, links):
                raise RuntimeError("retention changed the wrong rows")
        return {"turns": turns, "links": links, "expired": expired, "db_bytes": copy.stat().st_size,
                "median_ms": round(statistics.median(times), 3)}


if __name__ == "__main__":
    print(json.dumps({"sqlite": sqlite3.sqlite_version, "results": [
        measure(turns, links, expired)
        for turns, links, expired in ((915, 111, 0), (915, 111, 30), (5000, 600, 160),
                                      (5000, 4500, 500), (5000, 144000, 0), (5000, 144000, 32))
    ]}, indent=2))
