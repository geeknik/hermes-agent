"""Shared attention command for interactive and standalone use."""

import json
import sqlite3

from .preferences import ACTIONS, change, visible
from .sources import collect

_USAGE = "hermes attention [all|weekly|--json|dismiss ID|snooze ID|ignore ID|restore ID]"


def render(args: list[str]) -> str:
    try:
        if len(args) == 2 and args[0] in ACTIONS:
            return change(collect(), *args)
        if args not in ([], ["all"], ["weekly"], ["--json"]):
            return _USAGE
        items = collect()
        if args == ["weekly"]:
            items = [i for i in items if i.weekly]
            if not items:
                return "No weekly observations available. Check enabled plugins with hermes plugins list."
        elif args != ["all"]:
            shown = visible(items)
            if items and not shown and not args:
                return "All reminders hidden. Use /attention all to review them."
            items = shown
    except (sqlite3.Error, OSError):
        return "Reminder preferences unavailable. Use /attention all."
    if args == ["--json"]:
        return json.dumps([{"id": i.key, "message": i.message, "command": i.command} for i in items], indent=2)
    if not items:
        return "Nothing needs attention."
    lines = [f"{i.key}  {i.message}  →  {i.command}" for i in items]
    lines.append("Reminder controls: /attention dismiss ID | snooze ID | ignore ID | restore ID | all | weekly")
    return "\n".join(lines)


def startup() -> str:
    try:
        items = visible(collect(), notify=True)
    except (OSError, sqlite3.Error):
        return ""
    if not items:
        return ""
    extra = f" (+{len(items) - 1} more)" if len(items) > 1 else ""
    return f"{items[0].message[:145]}{extra}  →  /attention"


def build_parser(subparsers):
    parser = subparsers.add_parser("attention", help="Review local maintenance and pending decisions", usage=_USAGE)
    parser.add_argument("args", nargs="*")
    parser.add_argument("--json", action="store_true")
    parser.set_defaults(func=lambda args: print(render(["--json"] if args.json else args.args)))
