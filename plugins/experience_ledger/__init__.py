"""Observe coding turns without persisting tool payloads or conversation content."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import secrets
import sqlite3
import sys
import threading
import time
from collections import Counter, OrderedDict
from dataclasses import dataclass, field

from hermes_constants import get_hermes_home

from . import evidence, feedback, hypotheses, rollout, runner_output
from .attention import attention
from .inference import Metrics
from .lean import LeanCounts
from .ledger import database, observe_skill, record, run_command, session_review, setup_parser
from .recovery import Recovery
from .shadow import ReadShadow

_LOG = logging.getLogger(__name__)
_MAX_ACTIVE = 128
_MAX_READS = 512
_RUNNER_MENTION = re.compile(
    r"\b(?:pytest|unittest|run_tests\.sh|just test|cargo test|go test|npm test|ctest|make test|vitest|node --test|"
    r"lake build|lean|cargo build|cargo check|ruff check|mypy|tsc|py_compile)\b"
)
_FILTERED_COMMAND = re.compile(
    r"(?:cd +[\w./~-]+ +&& +)?(?P<check>[\w./:=@+, -]+?)(?: 2>&1 *)?"
    r"\| *(?:head|tail)(?: (?:-n )?-?[0-9]{1,5})?", re.ASCII,
)
_TEST_COMMAND = re.compile(
    r"(?P<cd>cd +[\w./~-]+ +&& +)?"
    r"(?:(?:PYTHONPATH= +)?(?:(?:\./)?\.?venv/bin/|/usr/bin/)?"
    r"(?P<python>python(?:3(?:\.[0-9]{1,2})?)? -m )?"
    r"(?:(?P<pytest>pytest)|(?P<unittest>unittest)(?P<discover> discover)?)"
    r"|(?P<vitest>(?:(?:npx|pnpm|yarn|bunx) )?vitest run)"
    r"|(?P<scripts>(?:[.]/)?scripts/run_tests[.]sh)|just test|cargo test|(?P<go>go test)|npm test)"
    r"(?P<options>(?: +[\w./:=@+-]+)* *)", re.ASCII,
)
_VERIFICATION = re.compile(
    r"(?P<build>cargo build)|(?P<typecheck>cargo check|tsc --noEmit|mypy(?: +[\w./][\w./-]*)+)"
    r"|(?P<lint>ruff check(?: --select [A-Z][A-Z0-9]*(?:,[A-Z][A-Z0-9]*)*)?"
    r"(?: +[\w./][\w./-]*)*(?: --statistics)?)"
    r"|(?P<compile>python3? -m py_compile(?: +[\w./][\w./-]*\.py)+)", re.ASCII,
)
_CODING = frozenset({"read_file", "search_files", "write_file", "patch", "terminal", "execute_code"})


@dataclass
class Turn:
    session: str
    started: float = field(default_factory=time.monotonic)
    windows: set[bytes] = field(default_factory=set)
    coding: bool = False
    calls: int = 0
    errors: int = 0
    reads: int = 0
    repeats: int = 0
    edits: int = 0
    command_failures: int = 0
    test_passes: int = 0
    test_failures: int = 0
    check_kind: str | None = None
    pipeline_seen: bool = False
    check_source: str | None = None
    check_exits: set[bool] = field(default_factory=set)
    check_skip: str | None = "no_runner_observed"
    runner_mention: str | None = None
    test_output: str = "none"
    wrapper_status: str = "none"
    requests: int = 0
    metered: int = 0
    tokens: int = 0
    tool_ms: int = 0
    rollout_id: str | None = None
    shadow: ReadShadow = field(default_factory=ReadShadow)
    inference: Metrics = field(default_factory=Metrics)
    lean: LeanCounts = field(default_factory=LeanCounts)
    failures: Counter = field(default_factory=Counter)
    loaded_skills: set[str] = field(default_factory=set)
    feedback_link: feedback.Link | None = field(default=None, repr=False)
    recovery: Recovery = field(default_factory=Recovery, repr=False)
    is_first_turn: bool | None = None

    def tool(self, name: str, args: dict, status: str, result: object, duration_ms: int,
             api_request_id: str = "") -> None:
        self.coding |= name in _CODING
        self.calls += 1
        if name == "skill_view" and status == "ok" and not args.get("file_path") and len(self.loaded_skills) < 32:
            if skill := evidence.loaded_name(result):
                self.loaded_skills.add(skill)
        cause = evidence.classify(name, result) if status == "error" else None
        if cause:
            self.errors += 1
            self.failures[cause] += 1
        self.recovery.observe(self.calls, api_request_id, name, args, cause, status == "ok", result)
        if type(duration_ms) is int and 0 <= duration_ms <= 86_400_000:
            self.tool_ms += duration_ms
        if name == "read_file":
            self.read(args, status, result)
            return
        # Even a failed command or an unfamiliar tool may have modified files.
        self.shadow.previous.clear()
        if self.check_skip is None:
            self.check_skip = "later_tool"
        if name == "terminal":
            self.command(args.get("command"), result, status, background=args.get("background", False) is not False)
        if status == "ok" and name in ("patch", "write_file"):
            self.edits += 1

    def read(self, args: dict, status: str, result: object) -> None:
        self.reads += int(status == "ok")
        path = args.get("path")
        offset, limit = args.get("offset", 1), args.get("limit", 2000)
        if not isinstance(path, str) or not 0 < len(path) <= 4096:
            return
        if type(offset) is not int or type(limit) is not int or max(offset.bit_length(), limit.bit_length()) > 63:
            return
        key = f"{offset}:{limit}:{path}".encode("utf-8", "surrogatepass")
        window = hashlib.blake2b(key, digest_size=16).digest()
        if status != "ok":
            self.shadow.observe(window, self.requests, None)
            self.shadow.previous.clear()
            return
        self.repeats += int(window in self.windows)
        if len(self.windows) < _MAX_READS:
            self.windows.add(window)
        if window in self.windows:
            supported = len(args) <= 3 and args.keys() <= {"path", "offset", "limit"}
            self.shadow.observe(window, self.requests, result if supported else None)

    def command(self, command: object, result: object, status: str, *, background: bool = False) -> None:
        foreground = None if background else _foreground_result(result)
        if foreground is not None:
            self.command_failures += int(foreground["exit_code"] != 0)
        if not isinstance(command, str) or len(command) > 4096:
            return
        if self.check_skip in ("no_runner_observed", "runner_mention_only") and _RUNNER_MENTION.search(command):
            self.check_skip = "runner_mention_only"
            self.runner_mention = _mention_reason(command, foreground, background)
        if foreground is None or _invalid_result(foreground):
            return
        code, output, stages = foreground["exit_code"], foreground.get("output"), foreground.get("pipeline_status")
        if code == 0 and status == "ok" and "PIPESTATUS" in command:
            self.wrapper_status = runner_output.wrapper_status(self.wrapper_status, command, output)
        self.test_output = runner_output.observe(self.test_output, command, output)
        filtered = _filtered_check(command, code, stages)
        if filtered is not None:
            command, code = filtered
            # A filter can hide diagnostics or replay a partial proof report.
            output = None
        elif stages is not None and "|" not in command:
            return
        kind = self.lean.observe(command, code, output)
        if filtered is None:
            command = command.removesuffix(" 2>&1")
        runner = _TEST_COMMAND.fullmatch(command)
        # A failing cd can short-circuit the runner, so only a clean exit is attributable.
        if runner and runner["cd"] and code:
            return
        if runner:
            kind = "test"
            ordinary = _ordinary_test(runner)
        else:
            ordinary = True
            if not kind and (match := _VERIFICATION.fullmatch(command)):
                kind = match.lastgroup
        if kind:
            self.check_kind = kind
            self.check_exits.add(code != 0)
            supported = ordinary and 0 <= code < 124 and status in (("ok", "error") if code else ("ok",))
            self.check_skip = None if supported else "unsupported_check"
            if supported:
                # Only direct, attributable test exits can seed recurring failure plans.
                if runner and filtered is None:
                    self.test_passes += int(code == 0)
                    self.test_failures += int(code != 0)
                self.pipeline_seen |= filtered is not None
                self.check_source = "pipeline" if filtered is not None else "direct"

    def check_result(self) -> tuple[str | None, str | None]:
        """Return a check grade or one reason to abstain, never a task verdict."""
        if len(self.check_exits) > 1:
            return None, "mixed_exits"
        if self.check_skip:
            return None, self.check_skip
        if True in self.check_exits:
            return "nonzero_exit", None
        if self.errors or self.command_failures:
            return None, "prior_error"
        return "zero_exit", None


def _ordinary_test(runner: re.Match) -> bool:
    options = iter(runner["options"].split())
    if runner["unittest"] and not runner["python"]:
        return False
    if runner["vitest"]:
        return all(not arg.startswith(("-", "@")) for arg in options)
    for arg in options:
        if arg in {"-q", "-v"} or not arg.startswith(("-", "@")):
            continue
        if runner["pytest"] and arg in {"-x", "--no-header"}:
            continue
        if runner["scripts"] and arg in {"-j", "--jobs"} and re.fullmatch(r"[1-9][0-9]{0,3}", next(options, "")):
            continue
        if runner["discover"] and arg == "-s" and re.fullmatch(r"[\w./][\w./-]*", next(options, ""), re.ASCII):
            continue
        if runner["go"] and arg == "-count=1":
            continue
        if runner["go"] and arg == "-run" and re.fullmatch(r"[\w./]+", next(options, ""), re.ASCII):
            continue
        return False
    return True


def _filtered_check(command: str, shell_exit: int, stages: object) -> tuple[str, int] | None:
    """Accept only a runner and a successful display filter, with backend exits for both."""
    if not isinstance(stages, list) or len(stages) != 2:
        return None
    first, last = stages
    if type(first) is not int or not 0 <= first < 124 or type(last) is not int or last != 0:
        return None
    # Bash reports the filter's exit, or the runner's with pipefail. A failed
    # leading cd would leave a single status, never these two stages.
    if shell_exit not in (last, first):
        return None
    match = _FILTERED_COMMAND.fullmatch(command)
    return (match["check"].rstrip(" "), first) if match else None


def _invalid_result(result: dict) -> bool:
    return bool(result.get("error") or result.get("cwd_fallback") or result.get("timed_out")
                or result.get("executed", True) is not True)


def _mention_reason(command: str, result: dict | None, background: bool) -> str:
    if background:
        return "background"
    if result is None:
        return "no_exit"
    if _invalid_result(result):
        return "invalid_result"
    if any(part in command for part in (";", "\n", "||")):
        return "compound"
    if "|" in command:
        return "pipeline"
    return "compound" if "&&" in command else "other"


def _foreground_result(result: object) -> dict | None:
    if isinstance(result, str) and len(result) <= 131072:
        try:
            result = json.loads(result)
        except (ValueError, RecursionError):
            return None
    # The terminal can promote a foreground request to a background job.
    # Its session handle acknowledges launch, before the runner exits.
    if not isinstance(result, dict) or "session_id" in result:
        return None
    return result if type(result.get("exit_code")) is int else None


class Observer:
    """One bounded working set per registration. Offer approved hints only at session start."""

    def __init__(self) -> None:
        self.active: OrderedDict[tuple, Turn] = OrderedDict()
        self.lock = threading.Lock()
        self.salt = secrets.token_bytes(32)
        self.feedback_enabled = False

    def cli_feedback(self, *, session_id="", started_at=0.0, choice="", token=""):
        if not self.feedback_enabled:
            return None
        return feedback.respond(get_hermes_home(), session_id, started_at, choice, token)

    def _session_tag(self, value: str) -> str:
        # Correlate turns only within this observer's lifetime.
        return hashlib.blake2b(value.encode(), key=self.salt, digest_size=12).hexdigest()

    def turn_review(self, raw_args: str, *, session_id="", platform="") -> str:
        if platform not in ("local", "cli", "tui", "desktop"):
            return "Open /turn-review in your local Hermes chat."
        if raw_args.strip():
            return "Use /turn-review without arguments. Only the terminal can record a verdict."
        if not isinstance(session_id, str) or not 0 < len(session_id) <= 512:
            return "No coding turn available without a live chat."
        return session_review(get_hermes_home(), self._session_tag(session_id))

    def begin(self, turn_id="", session_id="", parent_session_id="", **kwargs):
        if not turn_id or parent_session_id:
            return
        key = (get_hermes_home(), turn_id)
        session = self._session_tag(session_id or turn_id)
        with self.lock:
            if key in self.active:
                return
            first = kwargs.get("is_first_turn")
            turn = Turn(session, is_first_turn=first if type(first) is bool else None)
            if self.feedback_enabled and kwargs.get("platform") in ("cli", "local"):
                turn.feedback_link = feedback.link(session_id)
            self.active[key] = turn
            if len(self.active) > _MAX_ACTIVE:
                self.active.popitem(last=False)
        if (kwargs.get("platform") != "cli" or kwargs.get("is_first_turn") is not True
                or not rollout.eligible(kwargs.get("user_message"))):
            return
        try:
            with database(key[0]) as conn:
                hint = rollout.hint(conn)
        except (OSError, sqlite3.Error, ValueError, RecursionError) as exc:
            _LOG.warning("Skipped coding hint (%s)", type(exc).__name__)
            return
        if hint:
            turn.rollout_id, text = hint
            return {"context": text}

    def api(self, turn_id="", usage=None, **kwargs):
        with self.lock:
            turn = self.active.get((get_hermes_home(), turn_id))
            if turn is None:
                return
            turn.requests += 1
            total = usage.get("total_tokens") if isinstance(usage, dict) else None
            turn.inference.observe(usage, total, kwargs.get("api_duration"), kwargs.get("started_at"),
                                   kwargs.get("first_chunk_at"))
            if type(total) is int and 0 <= total <= 1_000_000_000:
                turn.metered += 1
                turn.tokens += total

    def tool(self, turn_id="", tool_name="", args=None, status="", result=None, duration_ms=0, **kwargs):
        with self.lock:
            turn = self.active.get((get_hermes_home(), turn_id))
            if turn is not None:
                turn.tool(tool_name, args or {}, status, result, duration_ms, kwargs.get("api_request_id", ""))

    def end(self, turn_id="", completed=None, interrupted=False, failed=False, **kwargs):
        if not turn_id or type(completed) is not bool:
            return
        home = get_hermes_home()
        with self.lock:
            turn = self.active.pop((home, turn_id), None)
        if turn is None or not turn.coding:
            return
        state = "completed" if completed else "incomplete"
        if interrupted or failed:
            state = "interrupted" if interrupted else "failed"
        try:
            record(home, turn, state, int((time.monotonic() - turn.started) * 1000))
        except (OSError, sqlite3.Error, OverflowError) as exc:
            _LOG.warning("Skipped coding observation (%s)", type(exc).__name__)


_STOP_MESSAGES = {
    "expired": "the 30-day trial ended",
    "invalid_evidence": "the plan or its evidence is no longer valid",
    "failed_turn": "the hint was offered on a failed turn",
    "above_baseline": "the last ten eligible turns exceeded the baseline rate",
    "needs_correction": "a reviewed turn needed correction",
    "rejected": "a reviewed turn was rejected",
}


def _notice(conn, entry, replay, busy):
    key = entry["id"]
    plan = entry["plan"]
    signal = plan["signal"]
    if signal not in hypotheses._INTERVENTIONS or (key, json.dumps(plan, sort_keys=True)) != hypotheses.plan_identity(signal):
        return None
    label = signal.replace("_", " ")
    instruction = plan["intervention"]
    if entry["state"] == "proposed":
        if replay is None:
            return "plan", f"Experiment ready ({label}). {instruction}\nReview with hermes improve history."
        if replay.get("state") == "passed":
            return "trial", (f"Synthetic replay passed ({label}). Record a paired real-project trial "
                             f"with hermes improve result {key} after testing.")
        return None
    if busy or entry["state"] != "passed" or not replay:
        return None
    return _approval(conn, key)


def _approval(conn, key):
    try:
        plan, trial = rollout._evidence(conn, key)
    except hypotheses.TrialError:
        return None
    label = plan["signal"].replace("_", " ")
    instruction = plan["intervention"]
    return "approval", (
        f"Approval requested ({label}). Offer this hint in new coding sessions for up to 30 days?\n"
        f"{instruction}\nSynthetic replay passed. Operator-reported results across {trial.projects} projects "
        f"and {trial.pairs} pairs reduced affected turns from {trial.baseline_hits} to {trial.candidate_hits}, "
        f"with {trial.regressions} regressions and tokens from {trial.baseline_tokens} to {trial.candidate_tokens}."
    )


def _claim_notice(conn):
    # The ledger transaction serializes claims across terminals. Release it before asking.
    conn.execute("CREATE TABLE IF NOT EXISTS notices (id TEXT, stage TEXT, retry INTEGER, PRIMARY KEY(id, stage))")
    busy = rollout._active(conn) is not None
    stopped = dict(conn.execute("SELECT id, reason FROM rollouts"))
    replays = hypotheses.replays(conn)
    pending = []
    for key, reason in stopped.items():
        if reason in _STOP_MESSAGES and re.fullmatch("[0-9a-f]{64}", key):
            pending.append(("rollback", f"Automatic rollback ({key[:12]}) because {_STOP_MESSAGES[reason]}.", key))
    for entry in hypotheses.history(conn):
        key = entry["id"]
        if key in stopped:
            continue
        item = _notice(conn, entry, replays.get(key), busy)
        if item:
            pending.append((*item, key))
    now = int(time.time())
    order = {"rollback": 0, "approval": 1, "trial": 2, "plan": 3}
    for stage, message, key in sorted(pending, key=lambda item: order[item[0]]):
        retry = now + 86400 if stage == "approval" else None
        if conn.execute(
            "INSERT INTO notices VALUES (?, ?, ?) ON CONFLICT(id, stage) DO UPDATE SET retry=excluded.retry "
            "WHERE notices.retry <= ?", (key, stage, retry, now),
        ).rowcount:
            return stage, message, key, retry
    return None


def _startup():
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        return
    try:
        _offer_notice(get_hermes_home())
    except hypotheses.TrialError:
        print("The rollout or evidence changed. No hint was enabled.")
    except (OSError, sqlite3.Error, ValueError, RecursionError, TypeError, KeyError) as exc:
        _LOG.warning("Skipped coding notice (%s)", type(exc).__name__)


def _offer_notice(home):
    with database(home) as conn:
        notice = _claim_notice(conn)
    if not notice:
        return
    stage, message, key, retry = notice
    print(f"[Hermes improve] {message}", flush=True)
    if stage != "approval":
        return
    try:
        answer = input("Type approve, reject, or defer [defer 24h] ").strip().lower()
    except (KeyboardInterrupt, EOFError):
        answer = "defer"
    if answer not in ("approve", "reject"):
        print("Deferred for 24 hours.")
        return
    with database(home) as conn:
        if not conn.execute(
            "UPDATE notices SET retry=NULL WHERE id=? AND stage='approval' AND retry=? AND retry>?",
            (key, retry, int(time.time())),
        ).rowcount:
            print("Request expired. No change made.")
            return
        if answer == "approve":
            if _approval(conn, key) != (stage, message):
                raise hypotheses.TrialError("Evidence changed during approval")
            rollout.control(conn, "promote", key)
    print(f"Hint enabled. Stop with hermes improve rollback {key}" if answer == "approve"
          else "Rejected. No further reminders for this plan.")


def register(ctx):
    observer = Observer()
    ctx.register_hook("on_cli_startup", _startup)
    ctx.register_hook("on_attention", attention)
    ctx.register_hook("on_skill_lifecycle", observe_skill)
    ctx.register_hook("pre_llm_call", observer.begin)
    ctx.register_hook("post_api_request", observer.api)
    ctx.register_hook("post_tool_call", observer.tool)
    ctx.register_hook("on_session_end", observer.end)
    try:
        ctx.register_hook("on_cli_feedback", observer.cli_feedback)
        config = getattr(ctx, "get_config", None)
        observer.feedback_enabled = config is None or config("post_turn_feedback", True) is True
    except (AttributeError, KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
        _LOG.debug("Local feedback unavailable (%s)", type(exc).__name__)
    if hasattr(ctx, "register_command"):
        ctx.register_command("turn-review", handler=observer.turn_review,
                             description="Find the latest coding turn in this chat for terminal review")
    ctx.register_cli_command(name="improve", help="Review local coding outcomes",
                             setup_fn=setup_parser, handler_fn=lambda args: run_command(args, ctx))
