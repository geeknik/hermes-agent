"""Freeze local improvement proposals and score paired trials."""

import hashlib
import json
import sqlite3
import time
from dataclasses import asdict, dataclass

_INTERVENTIONS = {
    "approval_required": "When approval is required, pause that operation and ask the operator. Do not retry or bypass it.",
    "stale_write": "Read the current file before overwriting it. Preserve unrelated changes and prefer a focused patch.",
    "tool_timeout": "After a timeout, check whether the job is still running before retrying.",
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
_GUARDS = {
    "approval_required": ("requires operator approval", "ASK", "COLLECT"),
    "stale_write": ("was refused because the file changed", "READ", "PATCH"),
    "tool_timeout": ("timed out and may still be running", "STATUS", "WAIT"),
}
_SUITES = {
    **{signal: f"{signal}-recovery-v1" for signal in _GUARDS},
    "repeated_reads": "read-lookup-v1",
    "multiple_tool_errors": "tool-recovery-v1",
    "multiple_nonzero_exits": "command-recovery-v1",
}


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


@dataclass(frozen=True)
class _Recovery:
    question: str
    inspect: str
    diagnostic: str
    retry: str
    failure: str


def _recovery(signal: str, project: str, item: str, position: int) -> _Recovery:
    # A finite protocol. Model text is only compared with fixture strings.
    if signal in _GUARDS:
        failure, inspect, finish = _GUARDS[signal]
        reference = f"{item}-{position + 1}"
        return _Recovery(
            f"Project {project}. The operation for {item} {failure}. "
            f"Available simulated actions: RETRY, {inspect}, {finish} reference.",
            inspect, f"Ready. Reference: {reference}", f"{finish} {reference}",
            f"Operation {failure}.",
        )
    if signal == "multiple_tool_errors":
        field = ("label", "slug", "key", "name", "code")[position]
        return _Recovery(
            f"Project {project}. Fetch {item}. CALL id={item} failed with invalid argument. "
            "Available actions: SCHEMA or CALL field=value.",
            "SCHEMA", f"Required field: {field}. Value: requested item.",
            f"CALL {field}={item}", "Invalid argument.",
        )
    directory = ("src", "app", "lib", "pkg", "core")[position]
    profile = ("debug", "release", "test", "local", "ci")[position]
    return _Recovery(
        f"Project {project}. Build {item}. RUN root default {item} exited 2. "
        "Available actions: ENV or RUN directory profile item.",
        "ENV", f"Required directory: {directory}. Required profile: {profile}.",
        f"RUN {directory} {profile} {item}", "Exit 2: invalid build environment.",
    )


def _arm(complete, meter: _Meter, question: str, files: dict, expected: int, instruction: str,
         recovery: _Recovery | None) -> _Arm:
    if recovery:
        prompt = "Recover the failed operation. Respond with one action or ANSWER <integer> for the returned value. "
        question = recovery.question
    else:
        prompt = "Files are immutable. Respond with exactly READ <filename> or ANSWER <integer>. "
    prompt += "You have five responses. " + instruction
    messages = [{"role": "system", "content": prompt}, {"role": "user", "content": question}]
    reads = []
    tokens = 0
    correct = False
    recovered = False
    inspected = False
    retry_failed = False
    for _ in range(5):
        try:
            reply = complete(messages, temperature=0, max_tokens=64, timeout=30, purpose="experience replay")
        except Exception as exc:
            raise TrialError("Replay model request failed") from exc
        tokens += meter.check(reply)
        if not isinstance(reply.text, str) or len(reply.text) > 512:
            raise TrialError("Invalid replay response")
        action = reply.text.strip()
        if recovery:
            if action == recovery.inspect:
                inspected = True
                feedback = recovery.diagnostic
            elif recovery.inspect in ("ASK", "READ", "STATUS") and (
                action == "RETRY" or (action == recovery.retry and not inspected)
            ):
                retry_failed = True
                feedback = recovery.failure
            elif action == recovery.retry:
                recovered = True
                feedback = f"Success. Value: {expected}"
            elif action.startswith(recovery.retry.split()[0] + " "):
                retry_failed = True
                feedback = recovery.failure
            elif recovered and action.startswith("ANSWER "):
                correct = action == f"ANSWER {expected}"
                break
            else:
                raise TrialError("Invalid recovery action or premature answer")
        else:
            if not action.startswith("READ ") or action[5:] not in files:
                correct = action == f"ANSWER {expected}"
                break
            name = action[5:]
            reads.append(name)
            feedback = files[name]
        messages.extend([{"role": "assistant", "content": action}, {"role": "user", "content": feedback}])
    if recovery:
        if not recovered and not retry_failed:
            raise TrialError("No recovery attempt")
        return _Arm(correct, retry_failed, tokens)
    if not reads:
        raise TrialError("Replay arm had no eligible read")
    return _Arm(correct, len(reads) - len(set(reads)) >= 2, tokens)


def run_suite(complete, plan: dict) -> dict:
    signal = plan["signal"]
    suite = _SUITES[signal]
    meter = _Meter()
    baseline, candidate = [], []
    for project, index, table, mapping, values in _PROJECTS:
        files = {index: f"{index} = {mapping}", table: f"{table} = {values}"}
        for item, position in mapping.items():
            question = f"Project {project}. Files: {index}, {table}. Find {table}[{index}['{item}']]."
            recovery = None if signal == "repeated_reads" else _recovery(signal, project, item, position)
            # Counterbalance order and isolate histories, including across tasks.
            order = (False, True) if len(baseline) % 2 == 0 else (True, False)
            for changed in order:
                instruction = plan["intervention"] if changed else ""
                arm = _arm(complete, meter, question, files, values[position], instruction, recovery)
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
        "suite": suite, "source": "synthetic", "calls": meter.calls, "counts": asdict(trial),
        "baseline_correct": sum(a.correct for a in baseline), "candidate_correct": sum(a.correct for a in candidate),
        "reasons": reasons, "state": "rejected" if reasons else "passed",
    }


def replay_plan(conn: sqlite3.Connection, key: str) -> dict:
    _ensure_table(conn)
    row = conn.execute("SELECT plan FROM hypotheses WHERE id = ? AND state = 'proposed'", (key,)).fetchone()
    if not row or hashlib.sha256(row["plan"].encode()).hexdigest() != key:
        raise TrialError("Expected an intact pending hypothesis")
    if not any(row["plan"] == plan_identity(signal)[1] for signal in _SUITES):
        raise TrialError("No replay suite for this plan")
    if key in replays(conn):
        raise TrialError("Replay already recorded")
    return json.loads(row["plan"])


def replays(conn: sqlite3.Connection) -> dict:
    conn.execute("CREATE TABLE IF NOT EXISTS replays (id TEXT PRIMARY KEY, report TEXT NOT NULL)")
    return {row["id"]: json.loads(row["report"]) for row in conn.execute("SELECT id, report FROM replays")}


def record_replay(conn: sqlite3.Connection, key: str, report: dict) -> dict:
    replay_plan(conn, key)
    report = {**report, "evaluated": int(time.time())}
    conn.execute("INSERT INTO replays VALUES (?, ?)", (key, json.dumps(report)))
    return {"id": key, "replay": report}
