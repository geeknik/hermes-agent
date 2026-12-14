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
            advice = ". Check for overlapping proposals" if kind == "memory" and len(names) > 1 else ""
            yield Item(kind, f"Pending {label} changes to review: {count}{advice}", f"/{kind} pending", fingerprint(names))


def _skills():
    from hermes_cli.attention.enrollment import unmanaged
    from tools import skill_usage

    names = unmanaged()
    if names:
        usage = skill_usage.load_usage()
        repeated = [name for name in names if type(usage.get(name, {}).get("use_count")) is int
                    and usage[name]["use_count"] >= 3]
        detail = f" ({len(repeated)} used at least three times)" if repeated else ""
        yield Item("unmanaged", f"Local skills outside automatic maintenance: {len(names)}{detail}. Preview enrollment",
                   "hermes curator adopt --all-unmanaged --dry-run", fingerprint(names))
    stale = [row["name"] for row in skill_usage.curated_report()
             if row.get("state") == "stale" and not row.get("pinned")]
    if stale:
        yield Item("stale", f"{len(stale)} stale skills may be archived. Review before pinning",
                   "hermes curator status", fingerprint(stale))


def _report_issues(folder: str):
    root = get_hermes_home() / "logs" / "curator"
    path = Path(folder)
    if (path.parent != root or root.is_symlink() or root.parent.is_symlink()
            or not re.fullmatch(r"[0-9]{8}-[0-9]{6}(-[0-9]+)?", path.name)):
        return
    report = _cached(path / "run.json", 2_000_000)
    rows = report.get("curation_metrics", {}).get("skills", [])
    for key, field, limit, advice in (
        ("conflicts", "open_conflicts", 0, "unresolved questions"),
        ("oversized", "body_chars", 24000, "bodies over the 24,000-character budget"),
    ):
        affected = [r["skill"] for r in rows if isinstance(r, dict) and isinstance(r.get("skill"), str)
                    and type(r.get(field)) is int and r[field] > limit]
        if affected:
            yield Item(key, f"Last curator report found {advice} in {len(affected)} skills. Check the report path",
                       "hermes curator status", fingerprint(affected))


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
    summary = state.get("last_run_summary") or ""
    if any(word in summary for word in ("failed", "invalid or unreadable", "character budget", "blocked")):
        yield Item("revision", "Curator reported a failed or blocked review", "hermes curator status")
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
