"""Profile-local inference counters and read-only paired benchmark decisions."""

import sqlite3
from dataclasses import dataclass

from .hypotheses import TrialError, _CRITERIA


def ensure_table(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS inference_turns (
            turn_id INTEGER PRIMARY KEY REFERENCES turns(id) ON DELETE CASCADE,
            timed_responses INTEGER NOT NULL, api_ms INTEGER NOT NULL,
            streamed_samples INTEGER NOT NULL, first_chunk_ms INTEGER NOT NULL,
            cache_samples INTEGER NOT NULL, prompt_tokens INTEGER NOT NULL,
            cache_read_tokens INTEGER NOT NULL, positive_usage INTEGER NOT NULL
        )
    """)


def _seconds(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value < 10**11


@dataclass
class Metrics:
    timed: int = 0
    api_ms: int = 0
    streamed: int = 0
    first_chunk_ms: int = 0
    cache_samples: int = 0
    prompt: int = 0
    cached: int = 0
    positive: int = 0

    def observe(self, usage, total, duration, start, first) -> None:
        if _seconds(duration) and duration <= 86400:
            self.timed += 1
            self.api_ms += round(duration * 1000)
            if _seconds(start) and _seconds(first) and start <= first <= start + duration:
                self.streamed += 1
                self.first_chunk_ms += round((first - start) * 1000)
        if type(total) is not int or not 0 < total <= 1_000_000_000:
            return
        self.positive += 1
        prompt, cached = usage.get("prompt_tokens"), usage.get("cache_read_tokens")
        if type(prompt) is int and type(cached) is int and 0 <= cached <= prompt <= total and prompt:
            self.cache_samples += 1
            self.prompt += prompt
            self.cached += cached

    def save(self, conn, number):
        conn.execute(
            "INSERT INTO inference_turns VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (number, self.timed, self.api_ms, self.streamed, self.first_chunk_ms,
             self.cache_samples, self.prompt, self.cached, self.positive),
        )


def report(conn, bounds=None):
    where = " WHERE recorded > ? AND recorded <= ?" if bounds else ""
    row = conn.execute(
        """SELECT sum(requests), sum(timed_responses), sum(api_ms), sum(streamed_samples),
                  sum(first_chunk_ms), sum(cache_samples), sum(prompt_tokens), sum(cache_read_tokens),
                  sum(verdict != 'unrated'), sum(verdict = 'verified' AND state = 'completed'),
                  sum(verdict != 'unrated' AND requests > 0 AND requests = positive_usage),
                  sum(CASE WHEN verdict != 'unrated' THEN tokens ELSE 0 END)
           FROM turns LEFT JOIN inference_turns ON id = turn_id""" + where, bounds or ()
    ).fetchone()
    (responses, timed, latency, streamed, first, samples, prompt, cached,
     reviewed, verified, measured, tokens) = (value or 0 for value in row)
    return {
        "responses": responses, "timed_responses": timed, "streamed_samples": streamed,
        "mean_response_ms": latency / timed if timed else None,
        "mean_first_chunk_ms": first / streamed if streamed else None,
        "cache_samples": samples, "prompt_tokens": prompt, "cache_read_tokens": cached,
        "cache_read_fraction": cached / prompt if prompt else None,
        "reviewed_tasks": reviewed, "metered_reviewed_tasks": measured, "verified_tasks": verified,
        "tokens_per_verified_task": tokens / verified if verified and measured == reviewed else None,
    }


# The read-only reminder and the benchmark must agree on usable measurements.
_MEASURED = (
    " FROM turns JOIN inference_turns ON id = turn_id"
    " WHERE requests > 0 AND requests = positive_usage AND requests = timed_responses"
    " AND api_ms > 0 AND state != 'interrupted'"
    " AND (verdict != 'verified' OR state = 'completed')"
)


def readiness(conn: sqlite3.Connection, now: int) -> dict:
    """Count individual turns only. Project and task equivalence require operator input."""
    reviewed, unrated = [], []
    reviewed_groups = set()
    depths = {}
    rows = conn.execute(
        "SELECT id, verdict, session_tag" + _MEASURED + " AND recorded BETWEEN ? AND ? ORDER BY id DESC LIMIT 5000",
        (now - 30 * 86400, now),
    )
    for number, verdict, group in rows:
        if verdict == "unrated":
            depth = depths.get(group, 0)
            unrated.append((depth, number))
            depths[group] = depth + 1
        else:
            reviewed.append(number)
            reviewed_groups.add(group)
    # Stable rounds across sessions, with recency breaking ties within each round.
    selected = sorted(unrated, key=lambda item: item[0])[:20]
    minimum = int(_CRITERIA["minimum_pairs"])
    projects = int(_CRITERIA["minimum_projects"])
    if len(reviewed) >= 2 * minimum:
        step = "Confirm matched tasks across projects before running hermes improve benchmark --help"
    elif unrated:
        step = "Inspect hermes improve observations --id NUMBER, then hermes improve review NUMBER VERDICT"
    else:
        step = "Collect more metered coding turns"
    return {
        "minimum_pairs": minimum, "minimum_projects": projects,
        "reviewed": len(reviewed), "unrated": len(unrated),
        "reviewed_session_groups": len(reviewed_groups),
        "measured_session_groups": len(reviewed_groups.union(depths)),
        "recent_reviewed_ids": reviewed[:20],
        "recent_unrated_ids": sorted((number for _, number in selected), reverse=True),
        "next_step": step,
    }


def _observation(conn, number):
    row = conn.execute(
        "SELECT state, verdict, tokens, api_ms, requests, cache_samples, prompt_tokens, cache_read_tokens"
        + _MEASURED + " AND id = ? AND verdict != 'unrated'", (number,)
    ).fetchone()
    if not row:
        raise TrialError("Each turn needs a consistent review and complete response timing and token usage")
    return row


def _arm(rows):
    successes = sum(row["verdict"] == "verified" for row in rows)
    tokens = sum(row["tokens"] for row in rows)
    prompt = sum(row["prompt_tokens"] for row in rows)
    cached = sum(row["cache_read_tokens"] for row in rows)
    return {"responses": sum(row["requests"] for row in rows),
            "cache_samples": sum(row["cache_samples"] for row in rows),
            "cache_read_fraction": cached / prompt if prompt else None,
            "verified": successes, "tokens": tokens, "api_ms": sum(row["api_ms"] for row in rows),
            "tokens_per_verified_task": tokens / successes if successes else None}


def benchmark(conn, pairs):
    """An operator supplies task matches. All measurements and verdicts come from retained turns."""
    if not int(_CRITERIA["minimum_pairs"]) <= len(pairs) <= 2500:
        raise TrialError("Supply 10 to 2500 distinct task pairs")
    projects = set()
    tasks = set()
    used = set()
    baseline, candidate = [], []
    for project, task, left, right in pairs:
        if not all(0 < value < 2**63 for value in (project, task, left, right)):
            raise TrialError("Project, task and observation numbers must be positive SQLite integers")
        if (project, task) in tasks or left == right or used.intersection((left, right)):
            raise TrialError("Duplicate workload or reused observation")
        projects.add(project)
        tasks.add((project, task))
        used.update((left, right))
        baseline.append(_observation(conn, left))
        candidate.append(_observation(conn, right))
    if len(projects) < int(_CRITERIA["minimum_projects"]):
        raise TrialError("Use at least two projects")
    regressions = sum(a["verdict"] == "verified" and b["verdict"] != "verified"
                      for a, b in zip(baseline, candidate))
    before, after = _arm(baseline), _arm(candidate)
    reasons = []
    if regressions:
        reasons.append("correctness_regression")
    if not after["verified"]:
        reasons.append("no_verified_tasks")
    if after["tokens"] > before["tokens"]:
        reasons.append("token_increase")
    if after["api_ms"] > before["api_ms"]:
        reasons.append("latency_increase")
    if all(after[key] >= before[key] for key in ("tokens", "api_ms")):
        reasons.append("no_efficiency_gain")
    return {"state": "rejected" if reasons else "passed", "reasons": reasons, "regressions": regressions,
            "pairs": len(pairs), "projects": len(projects), "baseline": before, "candidate": after}
