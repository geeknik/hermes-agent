"""Source checkout identity must survive a moving origin and unrelated local merges."""
import subprocess

import pytest

from hermes_cli import _startup_fast, banner, version_info


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    def git(*args):
        return subprocess.check_output(
            ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
            cwd=tmp_path, text=True, timeout=10,
        ).strip()

    git("init", "-q", "-b", "main")
    git("remote", "add", "origin", "git@github.com:geeknik/hermes-agent.git")
    git("commit", "--allow-empty", "-qm", "base")
    git("tag", "v1.0.2")
    git("branch", "vendor")
    git("commit", "--allow-empty", "-qm", "fork")
    monkeypatch.setattr("hermes_cli.config.get_project_root", lambda: tmp_path)
    monkeypatch.setattr("hermes_cli.update_channel.resolve_update_channel", lambda *args: "main")
    monkeypatch.setattr(banner, "get_version_info", lambda: version_info._git_version_info(tmp_path))
    return git


def test_version_reports_integrated_parent_not_remote_tip(checkout, capsys):
    git = checkout
    git("checkout", "-q", "vendor")
    git("commit", "--allow-empty", "-qm", "upstream")
    base = git("rev-parse", "HEAD")
    git("checkout", "-q", "main")
    git("merge", "--no-ff", "-qm", "merge(upstream): integrate release", "vendor")
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    git("commit", "--allow-empty", "-qm", "local fix")
    head = git("rev-parse", "HEAD")
    label = banner.format_banner_version_label()
    assert f"Hermes Agent v1.0.2+fork.3.g{head[:8]}" in label
    assert "geeknik Edition" in label
    _startup_fast.print_fast_version_info(check_updates=False)
    output = capsys.readouterr().out
    assert f"Upstream base: {base[:8]}" in output
    assert "Branch: main" in output and "Update channel: main" in output
    assert "Distribution: geeknik/hermes-agent" in output
    assert "2026.9.24" not in output
    git("tag", "-d", "v1.0.2")
    assert f"git+fork.3.g{head[:8]}" in banner.format_banner_version_label()


def test_missing_merge_does_not_invent_a_count_or_label_other_forks(checkout):
    label = banner.format_banner_version_label()
    assert "geeknik Edition" in label and "fork.0" not in label
    checkout("remote", "set-url", "origin", "https://github.com/other/hermes-agent.git")
    assert "geeknik Edition" not in banner.format_banner_version_label()


def test_fork_banner_links_only_to_fork_release_tags(checkout, tmp_path):
    assert banner.get_latest_release_tag(tmp_path) is None
    checkout("tag", "geeknik-v1.0.0")
    assert banner.get_latest_release_tag(tmp_path) == (
        "geeknik-v1.0.0", "https://github.com/geeknik/hermes-agent/releases/tag/geeknik-v1.0.0",
    )
