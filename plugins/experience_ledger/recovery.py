"""Follow the first comparable failure per turn. Persist only categories and counts."""

import hashlib
import json
import sqlite3
from dataclasses import dataclass

_TERMINAL_CAUSES = ("timeout", "execution", "prerequisite")
_STRATEGIES = ("unchanged", "after_other_calls", "changed_timeout", "changed_content")


def _digest(text: str) -> bytes:
    return hashlib.blake2b(text.encode("utf-8", "surrogatepass"), digest_size=16).digest()


def _identity(name: str, args: dict) -> tuple[bytes, bytes | int | None] | None:
    if name == "write_file":
        path, content = args.get("path"), args.get("content")
        if (isinstance(path, str) and 0 < len(path) <= 4096
                and isinstance(content, str) and len(content) <= 131072):
            return _digest(path), _digest(content)
        return None
    command, cwd, timeout = args.get("command"), args.get("workdir", ""), args.get("timeout")
    if (args.get("background", False) is not False or not isinstance(command, str)
            or not 0 < len(command) <= 4096 or not isinstance(cwd, str) or len(cwd) > 4096
            or (timeout is not None and (type(timeout) is not int or not 0 < timeout < 2**31))):
        return None
    return _digest(f"{len(cwd)}:{cwd}{command}"), timeout


def _payload(result: object) -> dict:
    if isinstance(result, str) and len(result) <= 131072:
        try:
            result = json.loads(result)
        except (ValueError, RecursionError):
            return {}
    return result if isinstance(result, dict) else {}


def _success(name: str, data: dict) -> bool:
    if (data.get("error") or data.get("timed_out") or data.get("success", True) is not True
            or data.get("executed", True) is not True or data.get("status") not in (None, "ok", "completed")):
        return False
    if name == "write_file":
        size = data.get("bytes_written")
        return data.get("verified") is True and type(size) is int and size >= 0 and not data.get("stale_write_blocked")
    code = data.get("exit_code")
    if type(code) is not int or code != 0 or "session_id" in data or data.get("cwd_fallback"):
        return False
    if "pipeline_status" not in data:
        return True
    stages = data["pipeline_status"]
    return (isinstance(stages, list) and 2 <= len(stages) <= 16
            and all(type(stage) is int and stage == 0 for stage in stages))


@dataclass(repr=False)
class Recovery:
    cause: str | None = None
    target: bytes = b""
    option: bytes | int | None = None
    failed_at: int = 0
    last_attempt: bytes = b""
    intervening: bytes = b""
    strategy: str | None = None
    first_success: bool = False
    calls_to_success: int | None = None

    def observe(self, number: int, request: str, name: str, args: dict, cause: str | None,
                ok: bool, result: object) -> None:
        if self.calls_to_success is not None or not isinstance(request, str) or not 0 < len(request) <= 512:
            return
        if not self.cause and cause not in (*_TERMINAL_CAUSES, "stale_write"):
            return
        batch = _digest(request)
        # Sibling calls were planned before the model could see the failure.
        if batch == self.last_attempt:
            return
        tool = "write_file" if (self.cause or cause) == "stale_write" else "terminal"
        identity = _identity(name, args) if name == tool else None
        if identity is None or (self.cause and identity[0] != self.target):
            if self.cause and not self.intervening:
                self.intervening = batch
            return
        if not self.cause:
            data = _payload(result)
            if "session_id" in data or data.get("cwd_fallback") or data.get("executed") is False:
                return
            self.cause, self.failed_at = cause, number
            self.target, self.option = identity
            self.last_attempt = batch
            return
        self.last_attempt = batch
        success = ok and _success(name, _payload(result))
        if self.strategy is None:
            if identity[1] != self.option:
                self.strategy = "changed_content" if tool == "write_file" else "changed_timeout"
            else:
                self.strategy = "after_other_calls" if self.intervening and self.intervening != batch else "unchanged"
            self.first_success = success
        if success:
            self.calls_to_success = number - self.failed_at

    def save(self, conn: sqlite3.Connection, number: int) -> None:
        # A row with no cause distinguishes unsupported errors from pre-collector history.
        conn.execute("INSERT INTO tool_recovery VALUES (?, ?, ?, ?, ?)",
                     (number, self.cause, self.strategy, self.first_success, self.calls_to_success))


def ensure_table(conn: sqlite3.Connection) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS tool_recovery ("
                 "turn_id INTEGER PRIMARY KEY REFERENCES turns(id) ON DELETE CASCADE,"
                 "cause TEXT, strategy TEXT, first_success INTEGER NOT NULL CHECK(first_success IN (0,1)),"
                 "calls_to_success INTEGER CHECK(calls_to_success > 0))")


def weekly(conn: sqlite3.Connection, start: int, end: int) -> dict:
    rows = conn.execute(
        "SELECT turn_id IS NULL, cause, strategy, count(*), sum(first_success),"
        " count(calls_to_success), round(avg(calls_to_success), 2)"
        " FROM turns LEFT JOIN tool_recovery ON id = turn_id"
        " WHERE recorded > ? AND recorded <= ? AND state != 'interrupted' AND errors > 0"
        " GROUP BY turn_id IS NULL, cause, strategy", (start, end),
    )
    by_cause: dict[str, dict] = {}
    unmeasured = unsupported = tracked = unmatched = 0
    for missing, cause, strategy, turns, first, eventual, mean in rows:
        if missing:
            unmeasured += turns
        elif cause not in (*_TERMINAL_CAUSES, "stale_write"):
            unsupported += turns
        else:
            tracked += turns
            if strategy not in _STRATEGIES:
                unmatched += turns
                continue
            by_cause.setdefault(cause, {})[strategy] = {
                "turns": turns, "first_successes": first, "eventual_successes": eventual,
                "mean_calls_to_success": mean,
            }
    return {"unmeasured_turns": unmeasured, "unsupported_turns": unsupported,
            "tracked_turns": tracked, "unmatched_turns": unmatched, "by_cause": by_cause}
