"""Compare unattended proposals by pinned entry and resulting text, scoped to one profile."""

import hashlib
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path

from approval import write_approval as wa
from hermes_constants import get_hermes_home
from tools.memory_tool_store import MemoryStore
from utils import atomic_json_write

_REJECTION_WINDOW = 30 * 86400
_MAX_REJECTIONS = 256


@dataclass(frozen=True)
class Edit:
    action: str
    before: str | None
    after: str | None


def edits(payload: dict) -> list[Edit]:
    """Mirror batch aliases and preserve whitespace on span edits."""
    operations = payload["operations"] if payload.get("action") == "batch" else [payload]
    result = []
    for op in operations:
        action = op["action"]
        before = op.get("matched_entry") if action != "add" else None
        content = op.get("content") or op.get("new_text") or ""
        if action == "patch":
            old = op["old_text"]
            after = before.replace(old, content, 1) if before and old and before.count(old) == 1 else None
        elif action == "remove":
            after = None
        elif action in ("add", "replace"):
            after = content.strip()
        else:
            raise ValueError("Unknown memory action")
        result.append(Edit(action, before, after))
    return result


@dataclass(frozen=True)
class Review:
    notice: str
    confirmation: str | None = None


def _verbatim_merge(changes: list[Edit]) -> bool:
    # Only count final output. A later patch could erase an intermediate copy.
    if len(changes) < 3 or changes[-1].action != "add":
        return False
    sources = [op.before for op in changes[:-1] if op.action == "remove" and op.before]
    return len(set(sources)) == len(changes) - 1 and "\n".join(sources) == changes[-1].after


# Generic framing in profile notes is not evidence of a shared subject.
_COMMON = frozenset("""
    about after again always before during every expects from have into keep
    must never only prefers requires should than that their them then they
    this user users wants when where which will with without
""".split())


def _subjects(text: str) -> set[str]:
    return {word for word in re.findall(r"[^\W_]+", text.casefold())
            if len(word) >= 4 and word.isalpha() and word not in _COMMON}


_RUN_CONTEXT = re.compile(
    r"\b(?:unattended|non[- ]interactive|sandbox(?:ed)?|"
    r"(?:this|current) (?:run|session|turn|environment))\b", re.IGNORECASE)
_RUN_LIMIT = re.compile(
    r"\b(?:blocks?|blocked|denied|disabled|disallowed|unavailable|cannot|can['’]t|"
    r"not (?:allowed|permitted|available)|requires? (?:an? )?attended)\b", re.IGNORECASE)


def _execution_limit(text: str) -> bool:
    """Look for a runtime constraint in the same sentence as its execution context."""
    return any(_RUN_CONTEXT.search(sentence) and _RUN_LIMIT.search(sentence)
               for sentence in re.split(r"[.!?;\n]", text))


_ABBREVIATIONS = {
    "requires": "needs", "require": "need", "using": "use",
    "configuration": "config", "directory": "dir", "repository": "repo",
    "identifier": "id", "environment": "env", "version": "ver",
}


def _subsequence(original: list[str], revised: list[str]) -> bool:
    remaining = iter(_ABBREVIATIONS.get(word, word) for word in original)
    return all(_ABBREVIATIONS.get(word, word) in remaining for word in revised)


def _only_shortens(before: str, after: str) -> bool:
    """Check ordered cuts first, then compare a failure and its workaround separately."""
    original = re.findall(r"\w+", before.casefold())
    revised = re.findall(r"\w+", after.casefold())
    if len(revised) >= len(original):
        return False
    if _subsequence(original, revised):
        return True

    # "Errors on uploads" can become "uploads fail". Keep the two clauses
    # separate so a new remedy cannot borrow its words from the failure.
    old = re.split(r"[;\n]|[.!?](?=\s)", before.casefold(), maxsplit=1)
    new = re.split(r"[;\n]|[.!?](?=\s)", after.casefold(), maxsplit=1)
    if len(old) != 2 or len(new) != 2:
        return False
    problem = re.findall(r"\w+", old[0])
    summary = re.findall(r"\w+", new[0])
    if not (len(summary) >= 2 and summary[-1] in {"fail", "fails", "failed"}
            and re.search(r"\b(?:errors?|fails?|failed) on\b", old[0])):
        return False
    remedy = re.findall(r"\w+", old[1])
    advice = re.findall(r"\w+", new[1])
    return (len(summary) < len(problem) and len(advice) >= 2 and advice[0] == "use"
            and _subsequence(problem, summary[:-1]) and _subsequence(remedy, advice[1:]))


_RUNTIME = re.compile(r"\b(?:python\d*|node(?:js)?|ruby|java|pip\d*|npm|venv)\b", re.IGNORECASE)
_OBSERVATION = re.compile(
    r"\b(?:default (?:python\d*|node|ruby|java|interpreter)|on (?:the )?path|"
    r"resolves? to|points? to|installed|available|is v?\d+\.\d+)\b", re.IGNORECASE)
_SCOPE = re.compile(
    r"\b(?:container|docker|gateway|login shell|interactive shell|cli session|ci runner|"
    r"system python|host [\w.-]+)\b|/(?:[\w.-]+/)*bin/[\w.-]+", re.IGNORECASE)
_REQUIREMENT = re.compile(r"\b(?:preflight|execution|exact|must|never|required|pins?|pinned)\b")


def _unscoped_observations(text: str) -> set[str]:
    # A separate clause naming a system binary cannot qualify a PATH observation.
    clauses = re.split(r"[;\n]|[.!?](?=\s|$)", text.replace("`", ""))
    return {clause.strip() for clause in clauses if _RUNTIME.search(clause)
            and _OBSERVATION.search(clause) and not _SCOPE.search(clause)}


def _revision_error(change: Edit) -> str | None:
    before, after = change.before or "", change.after
    if not after:
        return None
    if _only_shortens(before, after):
        return "Do not shorten existing memories just to save space. Leave the entry unchanged."
    if _unscoped_observations(after) - _unscoped_observations(before):
        return "Name the runtime context for each observation, such as the login shell or gateway."
    if _RUNTIME.search(before) or "runtime" in before.casefold():
        requirements = set(_REQUIREMENT.findall(before.casefold()))
        if requirements.difference(_REQUIREMENT.findall(after.casefold())):
            return "Preserve existing runtime requirements, including preflight and execution constraints."
    return None


def background_error(payload: dict) -> str | None:
    """Check complete results, including partial patches and direct additions."""
    changes = edits(payload)
    if any(op.after and _execution_limit(op.after) for op in changes):
        return ("Leave temporary execution limits out of memory. Preserve standing user "
                "instructions and do not infer preferences from blocked actions.")
    if _verbatim_merge(changes):
        return None
    for change in changes:
        if error := _revision_error(change):
            return error
    return _cohesion_error(changes)


def _cohesion_error(changes: list[Edit]) -> str | None:
    if all(op.action == "add" for op in changes):
        return None
    if any(op.action == "add" for op in changes):
        return ("Keep additions separate from changes to existing entries. "
                "Never remove a memory to make room for a new fact.")
    if any(not op.before for op in changes):
        return None  # Unverified legacy edits have their own refusal.
    texts = [text for op in changes for text in (op.before, op.after) if text]
    if len(texts) > 1:
        shared = _subjects(texts[0])
        if len(changes) > 1:
            # A container label may survive a short correction but cannot link separate edits.
            shared.difference_update({"entry", "memory", "project", "repo", "work"})
        for text in texts[1:]:
            shared.intersection_update(_subjects(text))
            if not shared:
                return ("No common subject found. Keep independent topics separate. "
                        "Preserve the subject of each entry or leave it unchanged.")
    return None


def blocked_ids(records: list[dict]) -> set[str]:
    """Old reviews can predate the staging rules. Never revive them on approval."""
    return {r["id"] for r in records
            if r.get("origin") == "background_review" and background_error(r["payload"])}


def review(record: dict) -> Review | None:
    """Bind explicit consent to the exact proposal shown in the pending list."""
    if record.get("origin") == "foreground":
        return None
    payload = record["payload"]
    changes = edits(payload)
    if any(op.action != "add" and not op.before for op in changes):
        # The store refuses these records even on individual approval.
        return Review("Unverified legacy proposal. Reject and recreate it.")
    if payload["target"] == "user":
        notice = "Profile change. Check standing instructions and permissions before confirming."
    elif all(op.action == "add" for op in changes):
        return None
    elif _verbatim_merge(changes):
        return Review(f"{len(changes) - 1} entries merged verbatim. Approve individually by ID.")
    else:
        notice = "Original text may be changed or lost. Confirm only if intentional."
    data = json.dumps([record["id"], payload], sort_keys=True)
    return Review(notice, hashlib.sha256(data.encode()).hexdigest()[:16])


def _fingerprint(payload: dict) -> str:
    # Preserve operation order: a later span can depend on an earlier edit.
    effects = [(op.action, op.before, op.after) for op in edits(payload)]
    if all(action == "remove" and before for action, before, _ in effects):
        effects.sort()
    data = json.dumps([payload["target"], effects], ensure_ascii=True)
    return hashlib.sha256(data.encode()).hexdigest()


def _pins(payload: dict) -> set[tuple[str, str]]:
    return {(payload["target"], op.before) for op in edits(payload) if op.before}


def _stale(changes: list[Edit], entries: list[str]) -> bool:
    """Replay in order. A later pin can refer to text produced within this batch."""
    working = entries.copy()
    for edit in changes:
        if edit.action == "add":
            if edit.after and edit.after not in working:
                working.append(edit.after)
            continue
        if not edit.before:
            return False  # Unpinned legacy edits have their own refusal.
        if edit.before not in working:
            return True
        working.remove(edit.before)
        if edit.after is not None:
            working.append(edit.after)
    return False


def stale_ids(records: list[dict]) -> set[str]:
    """Compare against disk once per target, independently of the caller's cached prompt.

    Use the whole file so a note hidden by checkout scope is not mistaken for a
    deletion. Approval still checks scope and pins under the store's write lock.
    """
    snapshots: dict[str, list[str] | None] = {}
    stale = set()
    for record in records:
        payload = record["payload"]
        changes = edits(payload)
        target = payload["target"]
        if not any(edit.before for edit in changes):
            continue
        if target not in snapshots:
            raw, ok = MemoryStore._read_raw_checked(MemoryStore._path_for(target))
            snapshots[target] = list(dict.fromkeys(MemoryStore._parse_entries(raw))) if ok else None
        entries = snapshots[target]
        if entries is not None and _stale(changes, entries):
            stale.add(record["id"])
    return stale


def overlapping(records: list[dict]) -> set[str]:
    owners = {}
    conflicts = set()
    for record in records:
        key = record["id"]
        for pin in _pins(record["payload"]):
            other = owners.setdefault(pin, key)
            if key != other:
                conflicts.update((key, other))
    return conflicts


def _history_path() -> Path:
    return get_hermes_home() / "pending" / "memory-rejections.json"


def _recent(path: Path) -> dict[str, int]:
    if not path.exists():
        return {}
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 32768:
        raise ValueError("Invalid rejection history")
    history = json.loads(path.read_text(encoding="utf-8-sig"))
    now = int(time.time())
    if not isinstance(history, dict) or len(history) > _MAX_REJECTIONS:
        raise ValueError("Invalid rejection history")
    return {key: stamp for key, stamp in history.items()
            if re.fullmatch("[a-f0-9]{64}", key) and type(stamp) is int and 0 <= now - stamp < _REJECTION_WINDOW}


def reject(key: str) -> bool:
    """Only explicit rejection remembers a decision. Approval also discards pending files."""
    if not re.fullmatch("[a-f0-9]{8}", key):
        return False
    path = _history_path()
    with MemoryStore._file_lock(path):
        record = wa.get_pending(wa.MEMORY, key)
        if not record:
            return False
        if record.get("origin") == "background_review" and review(record):
            history = _recent(path)
            digest = _fingerprint(record["payload"])
            history.pop(digest, None)
            history[digest] = int(time.time())
            atomic_json_write(path, dict(list(history.items())[-_MAX_REJECTIONS:]), mode=0o600)
        return wa.discard_pending(wa.MEMORY, key)


_PRUNE_BATCH = 50
_AUDIT_LIMIT = 256
_AUDIT_WINDOW = 30 * 86400


def _prune_selection() -> tuple[list[dict], str]:
    records = [r for r in wa.list_pending(wa.MEMORY) if r.get("origin") == "background_review"]
    # The first stale pin could precede a legacy operation with no pin.
    records = [r for r in records if all(e.action == "add" or isinstance(e.before, str) and e.before
                                         for e in edits(r["payload"]))]
    stale = stale_ids(records)
    selected = [r for r in records if r["id"] in stale][:_PRUNE_BATCH]
    seen = set()
    for record in selected:
        key = record["id"]
        if (not re.fullmatch("[a-f0-9]{8}", key) or key in seen
                or record["payload"]["target"] not in ("memory", "user")
                or record.get("subsystem") != wa.MEMORY or wa.get_pending(wa.MEMORY, key) != record):
            raise ValueError("Invalid pending proposal")
        seen.add(key)
    data = json.dumps([str(get_hermes_home()), selected], sort_keys=True, allow_nan=False)
    return selected, hashlib.sha256(data.encode()).hexdigest()[:16]


def _audit_path() -> Path:
    return get_hermes_home() / "pending" / "memory-prunes.json"


def prune_history() -> list[dict]:
    path = _audit_path()
    if path.is_symlink():
        raise ValueError("Invalid prune history")
    if not path.exists():
        return []
    if not path.is_file() or path.stat().st_size > 65536:
        raise ValueError("Invalid prune history")
    rows = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(rows, list) or len(rows) > _AUDIT_LIMIT:
        raise ValueError("Invalid prune history")
    now = int(time.time())
    recent = []
    for row in rows:
        if (not isinstance(row, dict) or set(row) != {"id", "time", "status"}
                or not re.fullmatch("[a-f0-9]{8}", row["id"]) or type(row["time"]) is not int
                or row["status"] not in ("requested", "pruned", "failed")):
            raise ValueError("Invalid prune record")
        if now - row["time"] < _AUDIT_WINDOW:
            recent.append(row)
    return recent


def prune_preview() -> tuple[list[str], str]:
    records, digest = _prune_selection()
    return [f"{r['id']} ({r['payload']['target']})" for r in records], digest


def prune_stale(digest: str) -> tuple[int, int] | None:
    """Serialize with review staging, rejection and both memory writers during revalidation."""
    with (MemoryStore._file_lock(_history_path()),
          MemoryStore._file_lock(MemoryStore._path_for("memory")),
          MemoryStore._file_lock(MemoryStore._path_for("user"))):
        records, current = _prune_selection()
        if not records or current != digest:
            return None
        stamp = int(time.time())
        batch = [{"id": r["id"], "time": stamp, "status": "requested"} for r in records]
        history = (prune_history() + batch)[-_AUDIT_LIMIT:]
        # Persist intent first. An interrupted cleanup must never claim an unverified outcome.
        atomic_json_write(_audit_path(), history, mode=0o600, fsync_dir=True)
        removed = 0
        for record, row in zip(records, batch):
            key = record["id"]
            if wa.get_pending(wa.MEMORY, key) == record and wa.discard_pending(wa.MEMORY, key):
                row["status"] = "pruned"
                removed += 1
            else:
                row["status"] = "failed"
        atomic_json_write(_audit_path(), history, mode=0o600, fsync_dir=True)
        return removed, len(batch) - removed


def stage(payload: dict, summary: str) -> dict:
    """Serialize check and publication across background reviewers and explicit rejections."""
    if reason := background_error(payload):
        return {"success": False, "error": reason + " Nothing staged."}
    path = _history_path()
    with MemoryStore._file_lock(path):
        digest = _fingerprint(payload)
        if digest in _recent(path):
            return {"success": False, "error": "Recently rejected memory proposal. Leave memory unchanged."}
        pins = _pins(payload)
        records = wa.list_pending(wa.MEMORY)
        inactive = stale_ids(records) | blocked_ids(records)
        for record in records:
            if record["id"] in inactive:
                continue
            pending = record["payload"]
            if digest == _fingerprint(pending):
                return {"success": True, "staged": True, "pending_id": record["id"],
                        "message": "Already awaiting review. Do not resubmit."}
            if pins.intersection(_pins(pending)):
                return {"success": False, "error": "An entry is already pending review. No changes staged."}
        record = wa.stage_write(wa.MEMORY, payload, summary=summary, origin=wa.current_origin())
        if wa.get_pending(wa.MEMORY, record["id"]) != record:
            raise OSError("Memory proposal was not persisted")
        return {"success": True, "staged": True, "proposal_staged": True, "pending_id": record["id"],
                "message": "Memory change staged for your approval. Review with /memory pending."}
