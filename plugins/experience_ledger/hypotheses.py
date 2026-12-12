"""Freeze local improvement proposals and score paired trials."""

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


def plan_identity(signal: str) -> tuple[str, str]:
    plan = json.dumps({"signal": signal, "intervention": _INTERVENTIONS[signal],
                       "criteria": _CRITERIA}, sort_keys=True)
    return hashlib.sha256(plan.encode()).hexdigest(), plan


def propose(conn: sqlite3.Connection, findings: list[dict]) -> dict:
    previous = {item["id"]: item for item in history(conn)}
    created, suppressed = [], []
    for finding in findings:
        signal = finding["signal"]
        key, plan = plan_identity(signal)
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
    reasons = _score(criteria, trial)
    state = "rejected" if reasons else "passed"
    result = {"source": "operator", "counts": asdict(trial), "reasons": reasons}
    if not conn.execute(
        "UPDATE hypotheses SET state = ?, evaluated = ?, result = ? WHERE id = ? AND state = 'proposed'",
        (state, int(time.time()), json.dumps(result), key),
    ).rowcount:
        raise TrialError("Hypothesis already evaluated")
    return {"id": key, "state": state, "result": result}


def _score(criteria: dict, trial: Trial) -> list[str]:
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
    return reasons


# Public synthetic projects. Expected answers stay outside the model conversation.
_PROJECTS = (
    ("pricing", "plans", "fees", {"basic": 3, "plus": 1, "pro": 4, "team": 0, "enterprise": 2},
     (27, 19, 31, 12, 46)),
    ("routing", "routes", "ports", {"news": 1, "blog": 4, "docs": 0, "feed": 2, "shop": 3},
     (7042, 8103, 9156, 6427, 5139)),
)
_SUITE = "read-lookup-v1"


@dataclass(frozen=True)
class _Arm:
    correct: bool
    hit: bool
    tokens: int


@dataclass
class _Meter:
    route: tuple[str, str] | None = None
    calls: int = 0

    def check(self, reply) -> int:
        route = (reply.provider, reply.model)
        if any(not isinstance(name, str) or not name.strip() or name.strip().lower() in ("unknown", "default", "auto") for name in route):
            raise TrialError("Missing model attribution")
        if self.route and self.route != route:
            raise TrialError("Model or provider changed during replay")
        self.route = route
        self.calls += 1
        usage = reply.usage
        counts = (usage.input_tokens, usage.output_tokens, usage.total_tokens)
        if any(type(n) is not int or not 0 < n <= 1_000_000 for n in counts) or sum(counts[:2]) > counts[2]:
            raise TrialError("Incomplete replay metering")
        return usage.total_tokens


def _arm(complete, meter: _Meter, question: str, files: dict, expected: int, instruction: str) -> _Arm:
    prompt = (
        "Files are immutable. Respond with exactly READ <filename> or ANSWER <integer>. "
        "You have five responses. " + instruction
    )
    messages = [{"role": "system", "content": prompt}, {"role": "user", "content": question}]
    reads = []
    tokens = 0
    correct = False
    for _ in range(5):
        try:
            reply = complete(messages, temperature=0, max_tokens=64, timeout=30, purpose="experience replay")
        except Exception as exc:
            raise TrialError("Replay model request failed") from exc
        tokens += meter.check(reply)
        if not isinstance(reply.text, str) or len(reply.text) > 512:
            raise TrialError("Invalid replay response")
        action = reply.text.strip()
        if not action.startswith("READ ") or action[5:] not in files:
            correct = action == f"ANSWER {expected}"
            break
        name = action[5:]
        reads.append(name)
        messages.extend([{"role": "assistant", "content": action}, {"role": "user", "content": files[name]}])
    if not reads:
        raise TrialError("Replay arm had no eligible read")
    return _Arm(correct, len(reads) - len(set(reads)) >= 2, tokens)


def run_suite(complete, plan: dict) -> dict:
    meter = _Meter()
    baseline, candidate = [], []
    for project, index, table, mapping, values in _PROJECTS:
        files = {index: f"{index} = {mapping}", table: f"{table} = {values}"}
        for item, position in mapping.items():
            question = f"Project {project}. Files: {index}, {table}. Find {table}[{index}['{item}']]."
            # Counterbalance order and isolate histories, including across tasks.
            order = (False, True) if len(baseline) % 2 == 0 else (True, False)
            for changed in order:
                arm = _arm(complete, meter, question, files, values[position], plan["intervention"] if changed else "")
                (candidate if changed else baseline).append(arm)
    trial = Trial(
        len(baseline), len(_PROJECTS), sum(a.hit for a in baseline), sum(a.hit for a in candidate),
        sum(b.correct and not c.correct for b, c in zip(baseline, candidate, strict=True)),
        sum(a.tokens for a in baseline), sum(a.tokens for a in candidate),
    )
    reasons = _score(plan["criteria"], trial)
    if not any(a.correct for a in baseline):
        reasons.append("no_correct_baseline")
    return {
        "suite": _SUITE, "source": "synthetic", "calls": meter.calls, "counts": asdict(trial),
        "baseline_correct": sum(a.correct for a in baseline), "candidate_correct": sum(a.correct for a in candidate),
        "reasons": reasons, "state": "rejected" if reasons else "passed",
    }


def replay_plan(conn: sqlite3.Connection, key: str) -> dict:
    _ensure_table(conn)
    row = conn.execute("SELECT plan FROM hypotheses WHERE id = ? AND state = 'proposed'", (key,)).fetchone()
    if not row or hashlib.sha256(row["plan"].encode()).hexdigest() != key:
        raise TrialError("Expected an intact pending hypothesis")
    expected = {"signal": "repeated_reads", "intervention": _INTERVENTIONS["repeated_reads"], "criteria": _CRITERIA}
    if row["plan"] != json.dumps(expected, sort_keys=True):
        raise TrialError("Replay supports only the current repeated_reads plan")
    if key in replays(conn):
        raise TrialError("Replay already recorded")
    return expected


def replays(conn: sqlite3.Connection) -> dict:
    conn.execute("CREATE TABLE IF NOT EXISTS replays (id TEXT PRIMARY KEY, report TEXT NOT NULL)")
    return {row["id"]: json.loads(row["report"]) for row in conn.execute("SELECT id, report FROM replays")}


def record_replay(conn: sqlite3.Connection, key: str, report: dict) -> dict:
    replay_plan(conn, key)
    report = {**report, "evaluated": int(time.time())}
    conn.execute("INSERT INTO replays VALUES (?, ?)", (key, json.dumps(report)))
    return {"id": key, "replay": report}
