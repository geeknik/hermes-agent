"""Display-only provenance for Git installs of the geeknik fork."""
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path

import hermes_cli
from hermes_cli import version_info
from hermes_cli._startup_fast import project_root_str
from hermes_cli.source_check import _git_stdout
from hermes_cli.source_releases import _GITHUB_ORIGIN
from hermes_cli.version_info import VersionInfo

_REPO = "geeknik/hermes-agent"
_SHA = re.compile("[0-9a-f]{40}")


@dataclass(frozen=True)
class ForkBuild:
    version: str
    commit: str
    date: str
    branch: str
    upstream: str | None
    count: int | None

    @property
    def display_version(self) -> str:
        return f"{self.version} · geeknik Edition"

    def label(self, channel: str | None, detailed: bool) -> str:
        title = f"Hermes Agent v{self.display_version} · {self.date}"
        if channel and channel != "main":
            title += f" · {channel}"
        if not detailed:
            return title
        return "\n".join((
            title, f"Distribution: {_REPO}", f"Branch: {self.branch}",
            f"Commit: {self.commit[:8]}", f"Upstream base: {(self.upstream or 'unknown')[:8]}",
            f"Fork commits: {self.count if self.count is not None else 'unknown'}",
            f"Update channel: {channel or 'unknown'}",
        ))


@lru_cache(maxsize=8)
def _provenance(root: Path, commit: str) -> tuple[str | None, int | None]:
    # A fetched remote tip can advance independently of the installed tree.
    # Only a marked integration merge records which parent came from upstream.
    if _git_stdout(["rev-parse", "--is-shallow-repository"], cwd=root, timeout=1) != "false":
        return None, None
    parents = _git_stdout([
        "log", "--no-show-signature", "--first-parent", "--merges", "-1",
        "--grep=^merge(upstream):", "--format=%P", commit,
    ], cwd=root, timeout=1)
    pair = (parents or "").split()
    if len(pair) != 2 or not _SHA.fullmatch(pair[1]):
        return None, None
    base = pair[1]
    count = _git_stdout(["rev-list", "--count", f"{base}..{commit}"], cwd=root, timeout=1)
    return base, int(count) if count and re.fullmatch("[0-9]{1,12}", count) else None


def is_fork_origin(root: Path) -> bool:
    origin = _git_stdout(["config", "--get", "remote.origin.url"], cwd=root, timeout=1)
    match = _GITHUB_ORIGIN.fullmatch(origin or "")
    return match is not None and match[1].lower() == _REPO


def fork_release(root: Path) -> tuple[str, str] | None:
    tag = _git_stdout(["describe", "--tags", "--exact-match", "--match", "geeknik-v*"], cwd=root, timeout=1)
    if tag and re.fullmatch(r"geeknik-v[0-9]+\.[0-9]+\.[0-9]+", tag):
        return tag, f"https://github.com/{_REPO}/releases/tag/{tag}"
    return None


def fork_build(root: Path, info: VersionInfo) -> ForkBuild | None:
    commit = info.commit
    if info.source != "git" or not commit or not _SHA.fullmatch(commit) or not (root / ".git").exists():
        return None
    if not is_fork_origin(root):
        return None
    upstream, count = _provenance(root, commit)
    suffix = f"fork.{count}" if count is not None else "fork"
    base = info.base_version if info.base_version != "unknown" else "git"
    version = f"{base}+{suffix}.g{commit[:8]}"
    date = "date unknown"
    if info.commit_date is not None and 0 <= info.commit_date <= 253402300799:
        date = datetime.fromtimestamp(info.commit_date, UTC).date().isoformat()
    branch = info.branch or "detached"
    if not re.fullmatch(r"[a-zA-Z0-9_./+-]{1,128}", branch):
        branch = "unknown"
    return ForkBuild(version + (".dirty" if info.dirty else ""), commit, date, branch, upstream, count)


@lru_cache(maxsize=1)
def runtime_build() -> ForkBuild | None:
    """Resolve once per running process, never for each gateway heartbeat."""
    return fork_build(Path(project_root_str()), version_info.get_version_info())


def session_version_fields() -> dict[str, str]:
    fields = {"version": version_info.get_version_info().base_version, "release_date": hermes_cli.__release_date__}
    if build := runtime_build():
        fields.update(display_version=build.display_version, release_date=build.date)
    return fields
