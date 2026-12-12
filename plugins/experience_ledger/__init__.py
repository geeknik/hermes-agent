"""Observe coding turns without persisting tool payloads or conversation content."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import secrets
import sqlite3
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field

from hermes_constants import get_hermes_home

from . import rollout
from .ledger import database, record, run_command, setup_parser
from .shadow import ReadShadow

_LOG = logging.getLogger(__name__)
_MAX_ACTIVE = 128
_MAX_READS = 512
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
    requests: int = 0
    metered: int = 0
    tokens: int = 0
    tool_ms: int = 0
    rollout_id: str | None = None
    shadow: ReadShadow = field(default_factory=ReadShadow)

    def tool(self, name: str, args: dict, status: str, result: object, duration_ms: int) -> None:
        self.coding |= name in _CODING
        self.calls += 1
        self.errors += int(status == "error")
        if type(duration_ms) is int and 0 <= duration_ms <= 86_400_000:
            self.tool_ms += duration_ms
        if name == "read_file":
            self.read(args, status, result)
            return
        # Even a failed command or an unfamiliar tool may have modified files.
        self.shadow.previous.clear()
        if name == "terminal":
            self.command(args.get("command"), result)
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

    def command(self, command: object, result: object) -> None:
        code = _exit_code(result)
        if code is None:
            return
        self.command_failures += int(code != 0)
        # Only a direct runner invocation. Shell pipelines and compound commands
        # can report an unrelated exit status.
        if not isinstance(command, str) or len(command) > 4096:
            return
        if re.fullmatch(
            r"(?:(?:python3? -m )?pytest|(?:[.]/)?scripts/run_tests[.]sh|just test|cargo test|go test|npm test)"
            r"(?: +[a-zA-Z0-9_./:=@+-]+)* *", command,
        ):
            self.test_passes += int(code == 0)
            self.test_failures += int(code != 0)


def _exit_code(result: object) -> int | None:
    if isinstance(result, str) and len(result) <= 131072:
        try:
            result = json.loads(result)
        except (ValueError, RecursionError):
            return None
    code = result.get("exit_code") if isinstance(result, dict) else None
    return code if type(code) is int else None


class Observer:
    """One bounded working set per registration. Offer approved hints only at session start."""

    def __init__(self) -> None:
        self.active: OrderedDict[tuple, Turn] = OrderedDict()
        self.lock = threading.Lock()
        self.salt = secrets.token_bytes(32)

    def begin(self, turn_id="", session_id="", parent_session_id="", **kwargs):
        if not turn_id or parent_session_id:
            return
        key = (get_hermes_home(), turn_id)
        # Correlate turns only within this observer's lifetime.
        session = hashlib.blake2b((session_id or turn_id).encode(), key=self.salt, digest_size=12).hexdigest()
        with self.lock:
            if key in self.active:
                return
            turn = Turn(session)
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
            if type(total) is int and 0 <= total <= 1_000_000_000:
                turn.metered += 1
                turn.tokens += total

    def tool(self, turn_id="", tool_name="", args=None, status="", result=None, duration_ms=0, **kwargs):
        with self.lock:
            turn = self.active.get((get_hermes_home(), turn_id))
            if turn is not None:
                turn.tool(tool_name, args or {}, status, result, duration_ms)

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


def register(ctx):
    observer = Observer()
    ctx.register_hook("pre_llm_call", observer.begin)
    ctx.register_hook("post_api_request", observer.api)
    ctx.register_hook("post_tool_call", observer.tool)
    ctx.register_hook("on_session_end", observer.end)
    ctx.register_cli_command(name="improve", help="Review local coding outcomes",
                             setup_fn=setup_parser, handler_fn=lambda args: run_command(args, ctx))
