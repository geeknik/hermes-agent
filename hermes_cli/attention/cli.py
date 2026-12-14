"""Shared attention command for interactive and standalone use."""

import json

from .sources import collect


def render(args: list[str]) -> str:
    if args not in ([], ["all"], ["--json"]):
        return "Usage: hermes attention [all|--json]"
    items = collect()
    if args == ["--json"]:
        return json.dumps([{"id": i.key, "message": i.message, "command": i.command} for i in items], indent=2)
    return "\n".join(f"{i.key}  {i.message}  →  {i.command}" for i in items) or "Nothing needs attention."


def startup() -> str:
    return ""


def build_parser(subparsers):
    parser = subparsers.add_parser("attention", help="Review local maintenance and pending decisions")
    parser.add_argument("args", nargs="*")
    parser.add_argument("--json", action="store_true")
    parser.set_defaults(func=lambda args: print(render(["--json"] if args.json else args.args)))
