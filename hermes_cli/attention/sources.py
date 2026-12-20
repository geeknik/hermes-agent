"""Local checks return fixed advice, never instructions taken from stored content."""

import hashlib
import json
import re
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from hermes_constants import get_hermes_home


@dataclass(frozen=True)
class Item:
    key: str
    message: str
    command: str
    revision: str = ""
    weekly: bool = False


def fingerprint(names: list[str]) -> str:
    return hashlib.sha256(json.dumps(sorted(names)).encode()).hexdigest()


def _cached(path: Path, limit: int = 262144) -> dict:
    if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
        return {}
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Oversized status file")
    record = json.loads(data)
    if not isinstance(record, dict):
        raise ValueError("Invalid status")
    return record


def _memory_advice(queue: Path, names: list[str]) -> str:
    # Reuse the approval screen's active/stale/blocked classification. Startup
    # must still show the count if the queue is large or a record is unreadable.
    if not 2 <= len(names) <= 32:
        return ""
    from hermes_cli.write_approval_commands import _pending_order

    try:
        records = []
        for name in names:
            record = _cached(queue / name, 16384)
            if (record.get("id") != Path(name).stem or record.get("subsystem") != "memory"
                    or record["payload"]["target"] not in ("memory", "user")):
                return ""
            records.append(record)
        for filename in ("MEMORY.md", "USER.md"):
            path = get_hermes_home() / "memories" / filename
            if path.is_symlink() or path.parent.is_symlink():
                return ""
            if path.exists() and (not path.is_file() or path.stat().st_size > 262144):
                return ""
        _, _, tags = _pending_order("memory", records)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return ""
    count = sum(tag == "overlap" for tag in tags.values())
    return f". {count} overlapping proposals" if count else ""


def _pending():
    for kind in ("memory", "skills"):
        queue = get_hermes_home() / "pending" / kind
        if queue.is_symlink() or queue.parent.is_symlink():
            raise ValueError("Unexpected queue link")
        names = []
        if queue.is_dir():
            for entry in queue.iterdir():
                if entry.suffix == ".json" and not entry.is_symlink() and entry.is_file():
                    names.append(entry.name)
                    if len(names) == 1000:
                        break
        if names:
            count = f"{len(names)}{'+' if len(names) == 1000 else ''}"
            label = "memory" if kind == "memory" else "skill"
            advice = _memory_advice(queue, names) if kind == "memory" else ""
            yield Item(kind, f"Pending {label} changes to review: {count}{advice}", f"/{kind} pending", fingerprint(names))


def _skill_label(name: str) -> str:
    return name if re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", name) else "(name hidden)"


def _preview(names: list[str]) -> str:
    shown = _skill_label(names[0])
    count = 1
    for name in names[1:3]:
        label = _skill_label(name)
        if len(shown) + len(label) + 2 > 64:
            break
        shown += f", {label}"
        count += 1
    return shown + (f" and {len(names) - count} more" if len(names) > count else "")


def _skills():
    from agent import curator
    from hermes_cli.attention.enrollment import unmanaged
    from tools import skill_usage

    names = unmanaged()
    batch = curator.enrollment_candidates(names) if names else []
    if batch:
        yield Item("auto-adopt", f"{len(batch)} will be adopted and pinned on the next curator run "
                   f"({_preview(batch)}). Exclude any you want to keep unmanaged",
                   "hermes curator list-unmanaged", fingerprint(batch))
    elif names:
        usage = skill_usage.load_usage()
        repeated = [name for name in names if type(usage.get(name, {}).get("use_count")) is int
                    and usage[name]["use_count"] >= 3]
        detail = f" ({len(repeated)} used at least three times)" if repeated else ""
        yield Item("unmanaged", f"Local skills outside automatic maintenance: {len(names)}{detail}. Preview enrollment",
                   "hermes curator adopt --all-unmanaged --dry-run", fingerprint(names))
    stale, held, enrolled = [], [], []
    for row in skill_usage.curated_report():
        if row.get("auto_adopted") and row.get("pinned"):
            enrolled.append(row["name"])
        if row.get("state") == "stale" and not row.get("pinned"):
            target = held if curator.needs_archive_review(row) else stale
            target.append(row["name"])
    if enrolled:
        yield Item("auto-pinned", f"Automatically enrolled and pinned ({_preview(enrolled)}). "
                   "Unpin to allow curator revisions and archival", "hermes curator status", fingerprint(enrolled))
    if held:
        noun = "skill" if len(held) == 1 else "skills"
        yield Item("archive-review", f"{len(held)} stale {noun} with no recorded uses ({_preview(held)}). "
                   "Review before manual archival", "hermes curator status", fingerprint(held))
    if stale:
        noun = "skill" if len(stale) == 1 else "skills"
        yield Item("stale", f"{len(stale)} stale {noun} ({_preview(stale)}) may be archived. Review before pinning",
                   "hermes curator status", fingerprint(stale))


def _report_issues(folder: str):
    root = get_hermes_home() / "logs" / "curator"
    path = Path(folder)
    if (path.parent != root or root.is_symlink() or root.parent.is_symlink()
            or not re.fullmatch(r"[0-9]{8}-[0-9]{6}(-[0-9]+)?", path.name)):
        return
    report = _cached(path / "run.json", 2_000_000)
    rows = report.get("curation_metrics", {}).get("skills", [])
    for key, field, limit in (("conflicts", "open_conflicts", 0), ("oversized", "body_chars", 24000)):
        affected = {r["skill"]: r[field] for r in rows if isinstance(r, dict) and isinstance(r.get("skill"), str)
                    and type(r.get(field)) is int and limit < r[field] <= 2**63 - 1}
        if not affected:
            continue
        names = sorted(affected, key=affected.__getitem__, reverse=True)
        noun = "skill" if len(names) == 1 else "skills"
        if key == "oversized":
            size = f"{affected[names[0]]:,} characters"
            detail = f"over the {limit:,}-character body limit ({'largest ' if len(names) > 1 else ''}{size})"
        else:
            detail = "with unresolved questions"
        message = f"Last report found {len(names)} {noun} ({_preview(names)}) {detail}"
        yield Item(key, message, "hermes curator status", fingerprint(names))


def _revision_issue(summary: str) -> str:
    # The library summary can contain arbitrary model prose. Only render known
    # outcomes from the final revision suffix emitted by the curator.
    summary = summary[-4096:]
    _, marker, revision = summary.rpartition("; revision: ")
    issues = []
    if summary.partition("; llm: ")[2].startswith(("error (", "error: ", "AIAgent import failed")):
        issues.append("Last library review failed")
    if not marker:
        return ". ".join(issues)
    for part in revision.split("; ", 3)[:3]:
        name, _, reason = part.partition(": ")
        if part == "revision failed":
            issues.append("Last revision failed")
        elif name.startswith("skipped "):
            if not re.fullmatch(
                r"(?:invalid or unreadable (?:references|skill body|evaluations)|"
                r"(?:references|skill body|evaluations) over the (?:120,000|24,000)-character budget)", reason
            ):
                reason = "check review inputs"
            issues.append(f"Last review skipped {_skill_label(name[8:])} ({reason})")
        elif issues and re.fullmatch(r"[1-9][0-9]{0,6} more skipped", part):
            issues[-1] += f" and {part}"
        elif reason in ("blocked", "skill write blocked by approval policy", "model unavailable",
                        "skill or evaluation inputs could not be read"):
            issues.append(f"Last review of {_skill_label(name)} ({reason})")
    return ". ".join(issues)


def _curator():
    from agent import curator

    state = curator.load_state()
    if state.get("paused") or not curator.is_enabled():
        yield Item("maintenance", "Automatic curation is paused or disabled. Check settings before enrolling skills",
                   "hermes curator status")
        return
    last = state.get("last_run_at")
    if last and time.time() - datetime.fromisoformat(last).timestamp() > curator.get_interval_hours() * 3600:
        yield Item("overdue", "Curator interval elapsed. Check gateway and idle time", "hermes curator status")
    issue = _revision_issue(state.get("last_run_summary") or "")
    if issue:
        yield Item("revision", issue, "hermes curator status", fingerprint([issue]))
    if state.get("last_report_path"):
        yield from _report_issues(state["last_report_path"])


def _gateway():
    state = _cached(get_hermes_home() / "gateway_state.json")
    if state.get("gateway_state") in ("failed", "error"):
        yield Item("gateway", "Gateway reported failure", "hermes gateway status")
    elif state.get("restart_requested") is True and state.get("gateway_state") in ("running", "draining"):
        yield Item("restart", "Gateway restart pending. Let active work finish", "hermes gateway status")


def _updates():
    from hermes_cli.config import get_project_root
    from hermes_cli.update_channel import install_id

    root = Path(get_project_root()).resolve()
    home = get_hermes_home().resolve()
    outcomes = _cached(home / "plugin-update-checks" / "auto-apply.json")
    failed = [name for name, outcome in outcomes.items() if isinstance(outcome, list) and len(outcome) == 2
              and outcome[0] in ("failed", "needs_review", "needs_hermes")]
    if failed:
        yield Item("plugins", f"Plugin updates needing review at last check: {len(failed)}",
                   "hermes plugins update --help", fingerprint(failed))
    cache = _cached(home / "source-checks" / f"{install_id(root)}.json")
    identity = cache.get("identity", {})
    status = cache.get("status", {})
    behind = status.get("behind")
    if (identity.get("root") == str(root) and identity.get("home") == str(home)
            and 0 <= time.time() - cache.get("ts", 0) < 86400
            and type(behind) is int and behind > 0 and not status.get("error")):
        yield Item("update", f"Last source check found {behind} commits available", "hermes update --help")


def _extensions():
    from hermes_cli.lifecycle import invoke_hook

    seen = set()
    for rows in invoke_hook("on_attention")[:16]:
        if not isinstance(rows, list):
            continue
        for row in rows[:12]:
            if not isinstance(row, dict) or row.keys() != {"id", "message", "command", "weekly"}:
                continue
            key, text, command = row["id"], row["message"], row["command"]
            if (not isinstance(key, str) or not re.fullmatch("[a-z][a-z0-9-]{0,30}", key)
                    or not isinstance(text, str) or not 0 < len(text) <= 220 or not text.isprintable()
                    or not isinstance(command, str) or not re.fullmatch(r"hermes(?: [a-z][a-z0-9-]{0,30}){1,3}", command)
                    or type(row["weekly"]) is not bool or key in seen):
                continue
            seen.add(key)
            yield Item("plugin-" + key, text, command, weekly=row["weekly"])
            if len(seen) >= 16:
                return


def collect() -> list[Item]:
    items = []
    for check in (_pending, _skills, _curator, _gateway, _updates, _extensions):
        try:
            items.extend(check())
        except (OSError, ValueError, TypeError, AttributeError, KeyError, RecursionError, OverflowError):
            items.append(Item(check.__name__[1:] + "-check", "Local status unavailable", "hermes doctor"))
    return items
