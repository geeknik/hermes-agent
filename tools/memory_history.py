"""Bounded write-ahead snapshots for /memory approvals, under the target file lock."""

import hashlib
import json
import logging
import re
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from pathlib import Path

from utils import atomic_json_write, atomic_write_bytes, fsync_directory

try:
    from cryptography import fernet
except ImportError:  # Minimal installations must still load ordinary memory.
    fernet = None

_proposal: ContextVar[str | None] = ContextVar("memory_proposal", default=None)
_DEPTH = 10
_TTL = 30 * 86400
_MAX_BYTES = 256 * 1024


@contextmanager
def approving(key: str):
    """Only operator-approved writes may retain deleted text."""
    if not re.fullmatch("[a-f0-9]{8}", key):
        raise ValueError("Invalid proposal ID")
    token = _proposal.set(key)
    try:
        yield
    finally:
        _proposal.reset(token)


def _digest(text: str | None) -> str:
    return hashlib.sha256(text.encode()).hexdigest() if text is not None else "missing"


def _read(path: Path, limit: int) -> str | None:
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("Invalid memory file")
    try:
        with path.open("rb") as f:
            data = f.read(limit + 1)
    except FileNotFoundError:
        return None
    if len(data) > limit:
        raise ValueError("Memory history size limit exceeded")
    return data.decode()


def normalized(text: str | None) -> str:
    """Match the store's utf-8-sig and universal-newline read."""
    return (text or "").removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")


@dataclass(frozen=True)
class Revision:
    proposal: str
    timestamp: int
    before: str | None
    after: str
    key: str


def _key(path: Path, proposal: str, timestamp: int, before: str | None, after: str) -> str:
    return _digest(json.dumps([path.name, proposal, timestamp, _digest(before), after]))[:16]


def _decode(path: Path, item: dict) -> Revision:
    if not isinstance(item, dict) or set(item) != set(Revision.__annotations__):
        raise ValueError("Invalid revision fields")
    row = Revision(**item)
    if (type(row.timestamp) is not int or not 0 <= row.timestamp <= 2**63 - 1
            or not isinstance(row.proposal, str) or not re.fullmatch("[a-f0-9]{8}", row.proposal)
            or not isinstance(row.after, str) or not re.fullmatch("[a-f0-9]{64}", row.after)
            or (row.before is not None and (not isinstance(row.before, str) or len(row.before.encode()) > _MAX_BYTES))
            or row.key != _key(path, row.proposal, row.timestamp, row.before, row.after)):
        raise ValueError("Invalid revision")
    return row


def _cipher(path: Path, *, create: bool):
    if fernet is None:
        raise ValueError("Memory history requires cryptography")
    key_path = path.with_suffix(".key")
    key = _read(key_path, 64)
    if key is None:
        if not create or path.exists():
            raise ValueError("Missing history key")
        key = fernet.Fernet.generate_key().decode("ascii")
        atomic_write_bytes(key_path, key.encode(), mode=0o600, fsync_dir=True)
    return fernet.Fernet(key.encode())


def _save(path: Path, rows: list[Revision]) -> None:
    raw = json.dumps([asdict(r) for r in rows], ensure_ascii=False).encode()
    token = _cipher(path, create=True).encrypt(raw)
    atomic_json_write(path, token.decode("ascii"), mode=0o600, fsync_dir=True)


def _load(path: Path) -> list[dict]:
    data = _read(path, 9 * _MAX_BYTES * _DEPTH)
    if data is None:
        return []
    token = json.loads(data)
    if fernet is None or not isinstance(token, str):
        raise ValueError("Invalid history envelope")
    try:
        items = json.loads(_cipher(path, create=False).decrypt(token.encode()))
    except fernet.InvalidToken:
        raise ValueError("Invalid history token") from None
    if not isinstance(items, list) or len(items) > _DEPTH:
        raise ValueError("Invalid history")
    return items


class Journal:
    """The atomic replacement of the target commits a prepared revision.

    A failed replacement or interrupted rollback leaves the previous bytes in
    place. Only the contiguous chain ending at the actual file is usable.
    """

    def __init__(self, path: Path):
        self.path = path
        self.index = path.with_suffix(".history.json")
        self.current = _read(path, _MAX_BYTES)
        items = _load(self.index)
        rows = [_decode(path, item) for item in items]
        expected = _digest(self.current)
        if rows and expected == _digest(rows[0].before):
            rows.pop(0)
        self.rows: list[Revision] = []
        now = int(time.time())
        for row in rows:
            if row.after != expected or not 0 <= now - row.timestamp < _TTL:
                break
            self.rows.append(row)
            expected = _digest(row.before)
        if len(self.rows) != len(items):
            _save(self.index, self.rows)

    def restore(self, row: Revision) -> None:
        if not self.rows or row != self.rows[0] or _read(self.path, _MAX_BYTES) != self.current:
            raise ValueError("Stale revision")
        if row.before is None:
            self.path.unlink()
            fsync_directory(self.path.parent)
        else:
            atomic_write_bytes(self.path, row.before.encode(), mode=0o600, fsync_dir=True)
        # Recovery also consumes this row if interrupted after replacing the target.
        try:
            _save(self.index, self.rows[1:])
        except (OSError, ValueError):
            logging.getLogger(__name__).warning("Memory restored. History cleanup deferred until next access.")


def commit(path: Path, raw: str, text: str) -> str | None:
    """Return None for ordinary writes and an empty ID for an approved no-op."""
    proposal = _proposal.get()
    if proposal is None:
        return None
    journal = Journal(path)
    if normalized(journal.current) != raw or len(text.encode()) > _MAX_BYTES:
        raise ValueError("Memory changed or too large")
    if text == journal.current:
        return ""
    timestamp = int(time.time())
    after = _digest(text)
    key = _key(path, proposal, timestamp, journal.current, after)
    row = Revision(proposal, timestamp, journal.current, after, key)
    _save(journal.index, [row, *journal.rows[:_DEPTH - 1]])
    if _read(path, _MAX_BYTES) != journal.current:
        raise ValueError("Memory changed during approval")
    atomic_write_bytes(path, text.encode(), mode=0o600, fsync_dir=True)
    return key
