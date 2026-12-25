"""Project notes stay within a local checkout, including tool error paths."""

import json

import pytest

from tools.memory_tool import MemoryStore


@pytest.fixture
def projects(tmp_path, monkeypatch):
    monkeypatch.setattr("tools.memory_tool.get_memory_dir", lambda: tmp_path)
    first, second = tmp_path / "a" / "app", tmp_path / "b" / "app"
    for root in first, second:
        (root / ".git").mkdir(parents=True)
        (root / "src").mkdir()
    return first.resolve(), second.resolve()


def test_project_visibility_and_locked_updates(projects, tmp_path, monkeypatch):
    first, second = projects
    note = f"[project:{first}] Private build recipe"
    other = f"app repo: {second}, run custom tests"
    path = tmp_path / "MEMORY.md"
    path.write_text("\n§\n".join([note, "Global convention", other]))
    monkeypatch.setenv("TERMINAL_CWD", str(first / "src"))
    store = MemoryStore()
    store.load_from_disk()
    snapshot = store.format_for_system_prompt("memory")
    assert snapshot and note in snapshot and other not in snapshot
    monkeypatch.setenv("TERMINAL_CWD", str(second))
    sibling = MemoryStore()
    sibling.load_from_disk()
    assert sibling.memory_entries == ["Global convention", other]
    assert sibling.patch("memory", "custom tests", "local checks")["success"]
    assert store.saved_entries("memory", [note]) == [note, "Global convention"]
    for result in (store.remove("memory", "checks"),
                   store.add("memory", "x" * 2200),
                   store.resolve_batch_entries("memory", [{"action": "remove", "old_text": "app repo"}])):
        assert not result["success"] and "local checks" not in json.dumps(result)
    assert store.patch("memory", "Private build", "Pinned build")["success"]
    assert store.format_for_system_prompt("memory") == snapshot
    store.load_from_disk()
    assert store.memory_entries == [note.replace("Private", "Pinned"), "Global convention"]
    sibling.load_from_disk()
    assert sibling.memory_entries == ["Global convention", other.replace("custom tests", "local checks")]


def test_scope_cannot_be_stripped_or_redirected(projects, tmp_path, monkeypatch):
    first, second = projects
    monkeypatch.setenv("TERMINAL_CWD", str(first))
    store = MemoryStore()
    prefix = f"[project:{first}]"
    assert store.add("memory", f"{prefix} local policy")["success"]
    assert store.add("memory", "Standing rule")["success"]
    assert not store.resolve_batch_entries("memory", [
        {"action": "patch", "old_text": "Standing rule", "content": f"{prefix} Standing rule"},
    ])["success"]
    assert store.remove("memory", "Standing rule")["success"]
    assert not store.add("memory", f"{prefix} extra\n§\nleaked")["success"]
    assert not store.patch("memory", prefix, "Global")["success"]
    assert not store.add("memory", f"[project:{second}] wrong project")["success"]
    assert not store.apply_batch("memory", [
        {"action": "remove", "old_text": "local policy"},
        {"action": "add", "content": "global policy"},
    ])["success"]
    monkeypatch.setenv("TERMINAL_CWD", str(tmp_path / "missing"))
    outside = MemoryStore()
    outside.load_from_disk()
    assert outside.format_for_system_prompt("memory") is None
    assert (tmp_path / "MEMORY.md").read_text() == f"{prefix} local policy"


def test_agent_pins_checkout_and_preserves_global_profile(projects, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from agent.agent_init import _init_memory
    from agent.system_prompt import _memory_parts

    first, second = projects
    monkeypatch.setenv("TERMINAL_CWD", str(second))
    monkeypatch.setenv("HOME", str(tmp_path))
    note = "~/a/app (App): custom test runner"
    (tmp_path / "MEMORY.md").write_text(note)
    (tmp_path / "USER.md").write_text("Always review before publishing.")
    agent = SimpleNamespace(session_cwd=str(first), enabled_toolsets=[], disabled_toolsets=[])
    _init_memory(agent, {}, False, "cli")
    prompt = "\n".join(_memory_parts(agent))
    assert note in prompt and "Always review" in prompt
    monkeypatch.setenv("TERMINAL_ENV", "ssh")
    _init_memory(agent, {}, False, "cli")
    prompt = "\n".join(_memory_parts(agent))
    assert note not in prompt and "Always review" in prompt


def test_hidden_notes_still_count_against_budget(projects, tmp_path):
    first, second = projects
    path = tmp_path / "MEMORY.md"
    hidden = f"[project:{first}] retained"
    path.write_text(hidden)
    store = MemoryStore(session_cwd=str(second), memory_char_limit=len(hidden) + 4)
    store.load_from_disk()
    assert not store.add("memory", "ab")["success"]
    assert store.add("memory", "a")["success"]
    assert path.read_text() == hidden + "\n§\na"
    assert store.remove("memory", "a")["success"]
    assert path.read_text() == hidden
