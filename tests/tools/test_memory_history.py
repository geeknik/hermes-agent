"""Operator-approved memory revisions, including failed writes and stale restores."""

import re

import pytest

from approval import write_approval as wa
from hermes_cli.write_approval_commands import handle_pending_subcommand
from tools.memory_tool import MemoryStore


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    result = MemoryStore()
    result.load_from_disk()
    return result


def command(store, args):
    answer = handle_pending_subcommand("memory", args.split(), memory_store=store)
    assert answer is not None
    return answer


def stage(target, operations):
    return wa.stage_write("memory", {"action": "batch", "target": target, "operations": operations},
                          summary="review", origin="foreground")["id"]


def approve(store, key):
    answer = command(store, f"approve {key}")
    assert "Approved 1" in answer
    match = re.search(r"/memory rollback (memory|user) [a-f0-9]{16}", answer)
    assert match
    return match[0].split(" ", 1)[1]


def test_rollback_is_ordered_and_preserves_bytes_and_snapshot(store):
    path = store._path_for("memory")
    original = b"\xef\xbb\xbfKeep this.\r\n"
    path.write_bytes(original)
    store.load_from_disk()
    snapshot = store.format_for_system_prompt("memory")
    first = approve(store, stage("memory", [
        {"action": "remove", "matched_entry": "Keep this.", "old_text": "Keep this."},
        {"action": "add", "content": "Rewritten."},
    ]))
    second = approve(store, stage("memory", [{"action": "add", "content": "Later."}]))
    listing = command(store, "history")
    assert "Keep this." not in path.with_suffix(".history.json").read_text()
    assert first.split()[-1] in listing and first not in listing and second in listing
    assert "Keep this." not in listing and "Rewritten." not in listing
    assert "Rolled back" not in command(store, first)
    assert store.memory_entries == ["Rewritten.", "Later."]
    assert "Rolled back" in command(store, second)
    assert store.memory_entries == ["Rewritten."]
    assert first in command(store, "history")
    assert "Rolled back" in command(store, first)
    assert store.memory_entries == ["Keep this."] and path.read_bytes() == original
    assert store.format_for_system_prompt("memory") == snapshot
    assert first not in command(store, "history")


def test_profile_rollback_checks_live_file_and_target(store):
    undo = approve(store, stage("user", [{"action": "add", "content": "Review before sending."}]))
    path = store._path_for("user")
    assert "Rolled back" not in command(store, undo.replace("user", "memory"))
    path.write_text("New instruction.")
    assert "Rolled back" not in command(store, undo)
    assert path.read_text() == "New instruction."


def test_journal_failure_leaves_proposal_and_memory_intact(store, monkeypatch):
    from tools import memory_history

    def fail(*args, **kwargs):
        raise OSError("private path")

    assert store.add("memory", "Original.")["success"]
    key = stage("memory", [{"action": "add", "content": "New."}])
    monkeypatch.setattr(memory_history, "atomic_json_write", fail)
    answer = command(store, f"approve {key}")
    assert "Approved 0" in answer and "private path" not in answer
    assert wa.get_pending("memory", key)
    assert store.memory_entries == ["Original."]
    assert store._path_for("memory").read_text() == "Original."


def test_failed_target_replace_does_not_publish_revision(store, monkeypatch):
    from tools import memory_history

    first = approve(store, stage("memory", [{"action": "add", "content": "First."}]))
    second = stage("memory", [{"action": "add", "content": "Second."}])

    def fail(*args, **kwargs):
        raise OSError("interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(memory_history, "atomic_write_bytes", fail)
        assert "Approved 0" in command(store, f"approve {second}")
    assert wa.get_pending("memory", second)
    listing = command(store, "history")
    assert first in listing and second not in listing
    assert "Rolled back" in command(store, first)
    assert not store._path_for("memory").exists()


def test_corrupt_history_cannot_overwrite_memory(store):
    undo = approve(store, stage("user", [{"action": "add", "content": "Keep this rule."}]))
    path = store._path_for("user")
    index = path.with_suffix(".history.json")
    data = index.read_text()
    index.write_text(data[:20] + ("A" if data[20] != "A" else "B") + data[21:])
    assert "unavailable" in command(store, undo)
    assert path.read_text() == "Keep this rule."


def test_project_rollback_needs_matching_checkout(store, tmp_path):
    project = tmp_path / "code"
    (project / ".git").mkdir(parents=True)
    local = MemoryStore(session_cwd=str(project))
    note = f"[project:{project.resolve()}] Run local tests."
    undo = approve(local, stage("memory", [{"action": "add", "content": note}]))
    assert "Rolled back" not in command(store, undo)
    assert "Rolled back" not in command(MemoryStore(memory_enabled=False), undo)
    assert "Rolled back" in command(local, undo)


def test_history_is_bounded_and_expired_revisions_are_not_restored(store, monkeypatch):
    from types import SimpleNamespace

    from tools import memory_history

    commands = [approve(store, stage("memory", [{"action": "add", "content": f"Note {i}."}]))
                for i in range(11)]
    rows = store.revisions("memory")
    assert len(rows) == 10 and commands[0].split()[-1] not in command(store, "history")
    monkeypatch.setattr(memory_history, "time", SimpleNamespace(time=lambda: rows[0][2] + 30 * 86400))
    assert "Rolled back" not in command(store, commands[-1])
    assert not store.revisions("memory")
    assert len(store.memory_entries) == 11


def test_rollback_survives_cleanup_failure(store, monkeypatch):
    from tools import memory_history

    first = approve(store, stage("memory", [{"action": "add", "content": "Earlier."}]))
    second = approve(store, stage("memory", [{"action": "add", "content": "Later."}]))

    def fail(*args, **kwargs):
        raise OSError("interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(memory_history, "atomic_json_write", fail)
        assert "Rolled back" in command(store, second)
    assert store.memory_entries == ["Earlier."]
    assert first in command(store, "history")
    assert "Rolled back" not in command(store, second)
