"""Freeze local improvement proposals and score operator-reported paired trials."""

import hashlib
import json
import sqlite3
import time
from dataclasses import asdict, dataclass

_INTERVENTIONS = {
    "operator_corrections": "Check the final diff against each requested acceptance condition before responding.",
    "failed_turns": "Start with a minimal reproduction and checkpoint verified progress before broadening scope.",
    "multiple_tool_errors": "After a tool error, check the argument schema before retrying.",
    "multiple_nonzero_exits": "After an unexpected nonzero exit, verify the working directory and prerequisites.",
    "repeated_reads": "Reuse a previous read window when the file is known to be unchanged.",
    "only_nonzero_test_exits": "Isolate and rerun the failing test after a fix before repeating the suite.",
}
_CRITERIA = {
    "protocol": "One eligible turn per arm per distinct held-out task, same model and budget",
    "minimum_pairs": 10,
    "minimum_projects": 2,
    "minimum_relative_signal_reduction_percent": 20,
    "minimum_baseline_hits": 1,
    "maximum_correct_to_incorrect": 0,
    "maximum_token_increase": 0,
}


class TrialError(ValueError):
    """Operator-facing errors without input data."""


@dataclass(frozen=True)
class Trial:
    pairs: int
    projects: int
    baseline_hits: int
    candidate_hits: int
    regressions: int
    baseline_tokens: int
    candidate_tokens: int

    def __post_init__(self):
        if (any(type(n) is not int or not 0 <= n <= 10**12 for n in asdict(self).values())
                or not 1 <= self.projects <= self.pairs <= 100_000
                or max(self.baseline_hits, self.candidate_hits, self.regressions) > self.pairs
                or min(self.baseline_tokens, self.candidate_tokens) < self.pairs):
            raise TrialError("Invalid paired trial counts or incomplete token totals")


def _ensure_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS hypotheses ("
        "id TEXT PRIMARY KEY, proposed INTEGER NOT NULL, plan TEXT NOT NULL, evidence TEXT NOT NULL,"
        "state TEXT NOT NULL DEFAULT 'proposed', evaluated INTEGER, result TEXT)"
    )


def history(conn: sqlite3.Connection) -> list[dict]:
    _ensure_table(conn)
    return [
        {**dict(row), "plan": json.loads(row["plan"]), "evidence": json.loads(row["evidence"]),
         "result": json.loads(row["result"]) if row["result"] else None}
        for row in conn.execute("SELECT * FROM hypotheses ORDER BY rowid DESC")
    ]


def propose(conn: sqlite3.Connection, findings: list[dict]) -> dict:
    previous = {item["id"]: item for item in history(conn)}
    created, suppressed = [], []
    for finding in findings:
        signal = finding["signal"]
        plan = json.dumps({"signal": signal, "intervention": _INTERVENTIONS[signal],
                           "criteria": _CRITERIA}, sort_keys=True)
        key = hashlib.sha256(plan.encode()).hexdigest()
        if key in previous:
            if previous[key]["state"] != "proposed":
                suppressed.append({"id": key, "signal": signal, "state": previous[key]["state"]})
            continue
        if len(previous) + len(created) >= 256:
            raise TrialError("Proposal registry full")
        evidence = {k: finding[k] for k in ("affected_turns", "eligible_turns", "affected_session_groups")}
        conn.execute(
            "INSERT INTO hypotheses (id, proposed, plan, evidence) VALUES (?, ?, ?, ?)",
            (key, int(time.time()), plan, json.dumps(evidence)),
        )
        created.append(key)
    return {"created": created, "pending": [h for h in history(conn) if h["state"] == "proposed"],
            "suppressed": suppressed}


def evaluate(conn: sqlite3.Connection, key: str, trial: Trial) -> dict:
    _ensure_table(conn)
    row = conn.execute("SELECT plan FROM hypotheses WHERE id = ? AND state = 'proposed'", (key,)).fetchone()
    if not row:
        raise TrialError("Unknown or already evaluated hypothesis")
    criteria = json.loads(row["plan"])["criteria"]
    if trial.pairs < criteria["minimum_pairs"] or trial.projects < criteria["minimum_projects"]:
        raise TrialError("Insufficient paired tasks or projects")
    reasons = []
    if trial.baseline_hits < criteria["minimum_baseline_hits"]:
        reasons.append("no_baseline_signal")
    elif 100 * trial.candidate_hits > (100 - criteria["minimum_relative_signal_reduction_percent"]) * trial.baseline_hits:
        reasons.append("insufficient_reduction")
    if trial.regressions > criteria["maximum_correct_to_incorrect"]:
        reasons.append("correctness_regression")
    if trial.candidate_tokens - trial.baseline_tokens > criteria["maximum_token_increase"]:
        reasons.append("token_increase")
    state = "rejected" if reasons else "passed"
    result = {"source": "operator", "counts": asdict(trial), "reasons": reasons}
    if not conn.execute(
        "UPDATE hypotheses SET state = ?, evaluated = ?, result = ? WHERE id = ? AND state = 'proposed'",
        (state, int(time.time()), json.dumps(result), key),
    ).rowcount:
        raise TrialError("Hypothesis already evaluated")
    return {"id": key, "state": state, "result": result}
