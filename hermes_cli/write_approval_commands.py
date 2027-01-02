#!/usr/bin/env python3
"""Shared handlers for the /memory and /skills write-approval subcommands."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import List, Optional

from approval import memory_review, write_approval as wa
from tools import memory_history


def _fmt_state(subsystem: str) -> str:
    on = wa.write_approval_enabled(subsystem)
    return f"{subsystem}.write_approval = {'on' if on else 'off'}"


def _pending_order(subsystem: str, records: list[dict]) -> tuple[list[dict], str, dict[str, str]]:
    """Place inactive proposals last and exclude them from overlap checks."""
    if subsystem != wa.MEMORY:
        return records, str(len(records)), {}
    stale = memory_review.stale_ids(records)
    blocked = memory_review.blocked_ids(records) - stale
    inactive = stale | blocked
    active = [r for r in records if r["id"] not in inactive]
    tags = {key: "overlap" for key in memory_review.overlapping(active)}
    tags.update(dict.fromkeys(stale, "stale"))
    tags.update(dict.fromkeys(blocked, "blocked"))
    counts = str(len(records))
    if inactive:
        counts = f"{len(active)} active, {len(stale)} stale"
        if blocked:
            counts += f", {len(blocked)} blocked"
        records = active + [r for r in records if r["id"] in inactive]
    return records, counts, tags


def _fmt_pending_list(subsystem: str) -> str:
    records = wa.list_pending(subsystem)
    if not records:
        return f"No pending {subsystem} writes."
    records, counts, tags = _pending_order(subsystem, records)
    lines = [f"Pending {subsystem} writes ({counts}):"]
    for r in records:
        origin = r.get("origin", "foreground")
        tag = " [auto]" if origin == "background_review" else ""
        status = tags.get(r["id"])
        if status:
            tag += f" [{status}]"
        lines.append(f"  {r['id']}{tag}  {r.get('summary', '')}")
        if subsystem == wa.MEMORY:
            lines.extend(f"      {line}" for line in _matched_entries(r["payload"]))
            if status == "stale":
                lines.append("      Source changed or result already present. Reject this proposal and review fresh changes.")
            elif status == "blocked":
                lines.append(f"      {memory_review.background_error(r['payload'])} Reject this proposal.")
            elif review := memory_review.review(r):
                lines.append(f"      {review.notice}")
                if review.confirmation:
                    lines.append(f"      /memory approve {r['id']} --confirm-change {review.confirmation}")
    lines.append("")
    lines.append(f"Apply: /{subsystem} approve <id>   Reject: /{subsystem} reject <id>")
    if subsystem == wa.SKILLS:
        lines.append("Review full diff: /skills diff <id>")
    return "\n".join(lines)


def handle_pending_subcommand(
    subsystem: str, args: list[str], *, memory_store=None, set_mode_fn=None) -> Optional[str]:
    """Dispatch a /memory or /skills write-approval subcommand.

    ``memory_store`` applies approved memory writes (CLI passes its live store; gateway a freshly
    loaded one); ``set_mode_fn`` persists the write_approval boolean. Returns text for the user,
    or None when the args are not a write-approval subcommand so the caller falls through to its
    other handling (e.g. /skills search).
    """
    if not args:
        return f"{_fmt_state(subsystem)}\n\n" + _fmt_pending_list(subsystem)
    sub, rest = args[0].lower(), args[1:]
    if subsystem == wa.MEMORY and sub == "prune-stale":
        return _prune_stale(rest)
    if subsystem == wa.MEMORY and sub in ("history", "rollback"):
        return _history(sub, rest, memory_store)
    if sub == "pending":
        return _fmt_pending_list(subsystem)
    if sub in {"approve", "apply"}:
        return _approve(subsystem, rest, memory_store)
    if sub in {"reject", "deny", "drop"}:
        return _reject(subsystem, rest)
    if sub == "diff" and subsystem == wa.SKILLS:
        return _diff(rest)
    if sub in {"approval", "mode"}:  # 'mode' kept as a back-compat alias
        return _set_approval(subsystem, rest, set_mode_fn)
    return None  # not ours — caller handles


def _prune_stale(args: list[str]) -> str:
    try:
        if not args:
            entries, digest = memory_review.prune_preview()
            if not entries:
                return "No stale background memory proposals."
            return "\n".join([f"Preview only. Remove {len(entries)} stale background proposal(s):",
                              *entries, "To discard these proposals permanently, run",
                              f"/memory prune-stale --confirm {digest}"])
        if args == ["history"]:
            lines = []
            for row in reversed(memory_review.prune_history()):
                date = datetime.fromtimestamp(row["time"], UTC).isoformat(timespec="seconds")
                lines.append(f"{date}  {row['id']}  {row['status']}")
            return "\n".join(lines) or "No recent memory pruning."
        if len(args) == 2 and args[0] == "--confirm" and re.fullmatch("[a-f0-9]{16}", args[1]):
            outcome = memory_review.prune_stale(args[1])
            if outcome is None:
                return "Preview no longer matches. Nothing removed. Run /memory prune-stale again."
            removed, failed = outcome
            return (f"Pruned {removed} stale background proposal(s). "
                    f"{failed} failed. See /memory prune-stale history.")
    except (OSError, ValueError, KeyError, TypeError, RecursionError, OverflowError, AttributeError):
        return "Could not finish pruning. Check /memory pending and /memory prune-stale history."
    return "Usage: /memory prune-stale [history | --confirm <digest>]"


def _history(sub: str, args: list[str], store) -> str:
    if store is None:
        return "Memory store unavailable."
    try:
        if sub == "history" and not args:
            lines = []
            for target in ("memory", "user"):
                for index, (key, proposal, stamp) in enumerate(store.revisions(target)):
                    date = datetime.fromtimestamp(stamp, UTC).isoformat(timespec="seconds")
                    action = f"/memory rollback {target} {key}" if index == 0 else f"{target} {key}"
                    lines.append(f"{date}  proposal {proposal}  {action}")
            return "\n".join(lines) or "No reversible memory approvals."
        if (sub == "rollback" and len(args) == 2 and args[0] in ("memory", "user")
                and re.fullmatch("[a-f0-9]{16}", args[1])):
            return store.rollback(args[0], args[1])
    except (OSError, ValueError, RecursionError):
        return "Memory history unavailable. Check file integrity and permissions."
    return "Usage: /memory history or /memory rollback <memory|user> <revision>"


def _usage(subsystem: str) -> str:
    return f"Usage: /{subsystem} approve|reject <id>  (or 'all')"


def _memory_refusal(records: list[dict], args: list[str]) -> str | None:
    """Check the entire selection before applying even the first write."""
    if memory_review.stale_ids(records):
        return "A source entry changed since it was staged. Nothing applied. See [stale] in /memory pending."
    if memory_review.blocked_ids(records):
        return "Blocked memory proposal. Nothing applied. See [blocked] in /memory pending."
    if args[0].lower() == "all":
        if memory_review.overlapping(records):
            return "Overlapping memory proposals. Nothing applied. Review /memory pending and decide by ID."
        if len(args) != 1 or any(memory_review.review(record) for record in records):
            return "Individual review required. Nothing applied. See /memory pending."
        return None
    review = memory_review.review(records[0])
    expected = ["--confirm-change", review.confirmation] if review and review.confirmation else []
    if args[1:] != expected:
        return "Confirmation missing or outdated. Nothing applied. Check the change in /memory pending."
    return None


def _approve(subsystem: str, rest: list[str], memory_store) -> str:
    if not rest:
        return _usage(subsystem)
    target = rest[0]
    records = wa.list_pending(subsystem)
    if not records:
        return f"No pending {subsystem} writes."
    if target.lower() == "all":
        targets = records
    else:
        rec = wa.get_pending(subsystem, target)
        if not rec or rec.get("id") != target:
            return f"No pending {subsystem} write with id '{target}'."
        targets = [rec]
    if subsystem == wa.MEMORY:
        if refusal := _memory_refusal(targets, rest):
            return refusal

    applied, failed, overwritten, patched, removed = 0, [], [], [], []
    undo = {}
    warnings = []
    for rec in targets:
        ok, msg, result = _apply_one(subsystem, rec, memory_store)
        if ok:
            wa.discard_pending(subsystem, rec["id"])
            applied += 1
            if subsystem == wa.MEMORY and result.get("revision"):
                undo[result["target"]] = result["revision"]
            if result.get("cron_warning"):
                warnings.append(f"{rec['id']}: {result['cron_warning']}")
            overwritten.extend(f"  {rec['id']}: {text}" for text in _changed_entries(result, "replaced"))
            patched.extend(f"  {rec['id']}: {text}" for text in _changed_entries(result, "patched"))
            removed.extend(f"  {rec['id']}: {text}" for text in _changed_entries(result, "removed"))
        else:
            failed.append(f"{rec['id']}: {msg}")

    out = [f"Approved {applied} {subsystem} write(s)."]
    out.extend(f"Undo latest: /memory rollback {target} {key}" for target, key in undo.items())
    out.extend(warnings)
    if overwritten:
        # A memory 'replace' overwrites the WHOLE matched entry (#117952); the approver
        # is the last person who can notice a clause went missing, so show what was lost.
        out.append("Overwrote entire entry (re-add anything you still need):")
        out.extend(overwritten)
    if patched:
        # A patch keeps the rest of the entry, so show it as it was, not as lost text.
        out.append("Patched entry (as it was before the edit):")
        out.extend(patched)
    if removed:
        out.append("Removed entry (re-add anything you still need):")
        out.extend(removed)
    if failed:
        out.append("Failed:")
        out.extend(f"  {f}" for f in failed)
    return "\n".join(out)


def _changed_entries(result: dict, kind: str) -> list[str]:
    """Full text of every entry a memory write changed, single-op or batch shape."""
    single = result.get(f"{kind}_entry")
    if kind == "patched" and single is None:
        single = result.get("patched_entry_before")
    batch = result.get(f"{kind}_entries") or {}
    return ([single] if single else []) + [batch[k] for k in sorted(batch, key=int)]


def _matched_entries(payload: dict) -> list[str]:
    """Display each pinned transition, including unchanged context around a patch."""
    lines = []
    for edit in memory_review.edits(payload):
        lines.append(f"{edit.action} ({payload.get('target', 'memory')})")
        if edit.action != "add" and not edit.before:
            lines.append("unpinned legacy target, reject and recreate before approving")
            continue
        if edit.before:
            lines.extend(f"- {line}" for line in edit.before.split("\n"))
        if edit.after is not None:
            lines.extend(f"+ {line}" for line in edit.after.split("\n"))
    return lines


def _pending_destination_write(destination: str, current_id: str) -> Optional[str]:
    """Check the live queue: earlier approvals may have succeeded or rolled back."""
    from agent.skill_utils import parse_frontmatter
    from tools.skill_manager_tool import _find_skill

    def normalize(name):
        return name.strip().replace("\\", "/").rstrip("/")

    # The replay resolver accepts literal display names, including slashes.
    # Do not rewrite a valid alias into the name of a different skill.
    target = _find_skill(destination)
    if not target:
        destination = normalize(destination)
        target = _find_skill(destination)
    directory_match = False
    if target:
        from tools.skills_tool import _skills_dir
        path = target["path"]
        directory_match = path.name == destination or (
            path.is_relative_to(_skills_dir()) and path.relative_to(_skills_dir()).as_posix() == destination
        )
    for record in wa.list_pending(wa.SKILLS):
        if record["id"] == current_id:
            continue
        payload = record["payload"]
        for op in payload.get("operations") or [payload]:
            name = op.get("name") or payload.get("name")
            if not name:
                continue
            # Resolve display-name aliases and distinguish same-named skills
            # in different categories. A pending create may not resolve yet.
            if op.get("action") == "create":
                if category := op.get("category"):
                    name = f"{category}/{name}"
                if not directory_match:
                    metadata, _ = parse_frontmatter((op.get("content") or "")[:4000])
                    if metadata.get("name") == destination:
                        return record["id"]
            found = _find_skill(name)
            if not found:
                name = normalize(name)
                found = _find_skill(name)
            if name == destination:
                return record["id"]
            if target and found:
                if target["path"].resolve() == found["path"].resolve():
                    return record["id"]
            elif "/" not in name or "/" not in destination:
                if name.rsplit("/", 1)[-1] == destination.rsplit("/", 1)[-1]:
                    return record["id"]
    return None


def _apply_one(subsystem: str, rec, memory_store):
    """``(ok, error, result)`` — *result* is the applier's full payload (empty on exceptions)."""
    payload = rec.get("payload", {})
    try:
        if subsystem == wa.MEMORY:
            if memory_store is None:
                return False, "memory store unavailable", {}
            # Desktop approvals enter here directly, including records from older versions.
            if rec.get("origin") == "background_review":
                if reason := memory_review.background_error(payload):
                    return False, reason, {}
                if memory_review.stale_ids([rec]):
                    return False, "Memory changed since it was staged. Nothing applied.", {}
            from tools.memory_tool import apply_memory_pending
            with memory_history.approving(rec["id"]):
                result = apply_memory_pending(payload, memory_store)
        else:
            from tools.skill_manager_tool import apply_skill_pending
            if payload.get("action") == "delete" and (dest := (payload.get("absorbed_into") or "").strip()):
                if pending := _pending_destination_write(dest, rec["id"]):
                    return False, (f"Kept the source skill. Review pending write {pending} to '{dest}', "
                                   "then verify it covers the source before approving deletion."), {}
            result = json.loads(apply_skill_pending(payload, origin=rec.get("origin", "foreground")))
        return bool(result.get("success")), result.get("error", ""), result
    except Exception as e:
        return False, str(e), {}


def _reject(subsystem: str, rest: list[str]) -> str:
    if not rest:
        return _usage(subsystem)

    def discard(key: str) -> bool:
        return memory_review.reject(key) if subsystem == wa.MEMORY else wa.discard_pending(subsystem, key)

    target = rest[0]
    try:
        if target.lower() == "all":
            n = sum(1 for rec in wa.list_pending(subsystem) if discard(rec["id"]))
            return f"Rejected {n} pending {subsystem} write(s)."
        if discard(target):
            return f"Rejected pending {subsystem} write '{target}'."
    except (OSError, ValueError, KeyError, TypeError):
        return f"Could not finish rejection. Check /{subsystem} pending for remaining proposals."
    return f"No pending {subsystem} write with id '{target}'."


def _diff(rest: list[str]) -> str:
    if not rest:
        return "Usage: /skills diff <id>"
    rec = wa.get_pending(wa.SKILLS, rest[0])
    if not rec:
        return f"No pending skill write with id '{rest[0]}'."
    return f"# Pending skill write {rec['id']}: {rec.get('summary', '')}\n\n" + wa.skill_pending_diff(rec)


_APPROVAL_VALUES = {
    **dict.fromkeys(("on", "true", "yes", "1", "enable", "enabled"), True),
    **dict.fromkeys(("off", "false", "no", "0", "disable", "disabled"), False)}


def _set_approval(subsystem: str, rest: list[str], set_mode_fn) -> str:
    """Turn the approval gate on/off for a subsystem."""
    if not rest:
        return (f"{_fmt_state(subsystem)}\n"
                f"Set with: /{subsystem} approval <on|off>")
    arg = rest[0].strip().lower()
    enabled = _APPROVAL_VALUES.get(arg)
    if enabled is None:
        return f"Invalid value '{arg}'. Use: on or off."
    if set_mode_fn is None:
        val = "true" if enabled else "false"
        return (f"To change the {subsystem} approval gate, run:\n"
                f"  hermes config set {subsystem}.write_approval {val}")
    try:
        if set_mode_fn(enabled) is False:  # the setter already said why
            return f"{subsystem}.write_approval was not changed."
    except Exception as e:
        return f"Failed to set {subsystem}.write_approval: {e}"
    return f"{subsystem}.write_approval set to '{'on' if enabled else 'off'}'."
