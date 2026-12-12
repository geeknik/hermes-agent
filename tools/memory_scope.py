"""Local checkout visibility for built-in memory. Never probe paths supplied by notes."""

import re
from pathlib import Path

from agent.coding_context import _git_root
from agent.runtime_cwd import process_cwd, scope_terminal_cwd, scoped_session_cwd
from terminal_backends.terminal_scope import terminal_env


def checkout(cwd: str | None, *, allow_launch: bool) -> Path | None:
    """Pin the local session root once. A missing declared cwd cannot select another repo."""
    if terminal_env("TERMINAL_ENV", "local").strip().lower() not in ("", "local"):
        return None
    raw = cwd or scoped_session_cwd() or scope_terminal_cwd() or (process_cwd() if allow_launch else "")
    if not raw:
        return None
    try:
        path = Path(raw).expanduser()
        if path.is_absolute() and path.is_dir():
            root = _git_root(path)
            if root and root != Path.home().resolve() and root.parent != root:
                return root
    except (OSError, RuntimeError, ValueError):
        return None
    return None


# Legacy notes commonly start with "app repo: /path/to/app, ..." or "~/src/app: ...".
# Never infer a scope from a bare name or an incidental path in prose.
_REPO = re.compile(r"^(?:[\w.-]+ )?repo: ((?:/|~/)[^,;\n]+)(?:[,;]|$)", re.IGNORECASE)
_HOME = re.compile(r"^(~/[^/:\s]+/[^:\n]+?)(?: \([\w.-]+\))?:\s")


def selector(entry: str) -> str | None:
    """None denotes global. An invalid explicit tag stays hidden everywhere."""
    if entry.lower().startswith("[project:"):
        path, end, body = entry[9:].partition("]")
        return path.strip() if end and body.strip() else ""
    match = _REPO.match(entry) or _HOME.match(entry)
    return match[1].strip() if match else None


def visible(entry: str, root: Path | None) -> bool:
    path = selector(entry)
    if path is None:
        return True
    if not root or not path or "\n" in path:
        return False
    if path.startswith("~/"):
        return root == Path.home() / path[2:] if not path.startswith("~//") else False
    return root == Path(path)


def valid_change(root: Path | None, before: list[str], after: list[str]) -> bool:
    """Keep rewrites within a single scope. Pure deletions need no destination."""
    old, new = set(before), set(after)
    removed, added = old - new, new - old
    if any("\r" in entry or "\n§\n" in entry or not visible(entry.strip(), root) for entry in added):
        return False
    if not removed or not added:
        return True
    return len({selector(e.strip()) is None for e in removed | added}) == 1


def restore(entries: list[str], hidden: dict[int, str]) -> list[str]:
    """Reinsert the locked snapshot's hidden notes without reordering either list."""
    if not hidden:
        return entries
    result = []
    offset = 0
    for count, (index, entry) in enumerate(hidden.items()):
        stop = index - count  # number of visible slots before this hidden entry
        result.extend(entries[offset:stop])
        result.append(entry)
        offset = stop
    result.extend(entries[offset:])
    return result
