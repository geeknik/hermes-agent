"""Per-task skill preloads through child construction and first-turn delivery."""

from types import SimpleNamespace

import pytest

from agent.subagents import spawn
from agent.subagents.child_run import _ChildRun
from agent.subagents.routes import TaskRoute


def _install(home, name, body):
    path = home / "skills" / name / "SKILL.md"
    path.parent.mkdir(parents=True)
    path.write_text(f"---\nname: {name}\ndescription: Test skill\n---\n{body}", encoding="utf-8")


def _run(monkeypatch, tasks, *, home=None, tools=("skill_view",), history=None):
    messages = []

    def build(**kwargs):
        def converse(user_message, **kw):
            messages.append(user_message)
            return {"final_response": "ok", "completed": True}

        return SimpleNamespace(
            _delegate_context=kwargs["context"], _delegate_profile_home=kwargs["profile_home"],
            valid_tool_names=tools, run_conversation=converse, _delegate_continue_history=history,
        )

    monkeypatch.setattr(spawn, "_build_child_preserving_parent_tools", build)
    creds = dict(provider="test", base_url=None, api_key=None, api_mode=None, model="test")
    parent = SimpleNamespace(_current_task_id=None)
    routes = [TaskRoute(creds, {}, profile_home=home) for _ in tasks]
    children, error = spawn._build_children(
        tasks, [], routes, top_role="leaf", max_iterations=2, parent_agent=parent,
        live_deleg_id=None, live_writers=[],
    )
    assert not error
    failures = []
    for idx, task, child in children:
        run = _ChildRun(child, parent, idx, task["goal"], None, None)
        _, failure, _ = run.await_child()
        if failure:
            failures.append(failure["error"])
    return messages, failures


def test_only_requested_child_gets_its_profile_skill(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    _install(tmp_path, "reports", "Parent guidance")
    home = tmp_path / "profiles" / "worker"
    _install(home, "reports", "Check the source table.")
    tasks = [
        {"goal": "Review totals", "context": "Shared brief", "skills": ["reports"]},
        {"goal": "Check spelling"},
    ]
    messages, failures = _run(monkeypatch, tasks, home=home)
    assert not failures
    first, second = messages
    assert first.startswith("CONTEXT:\nShared brief") and "Review totals" in first
    assert first.count("Check the source table.") == 1 and "Parent guidance" not in first
    assert second == "Check spelling"
    assert _run(monkeypatch, tasks[:1], home=home, history=[])[0] == ["Review totals"]


@pytest.mark.parametrize("skills", [
    "reports", [True], ["../reports"], ["reports", "reports"], ["missing"],
    ["reports", "extra"], ["a", "b", "c", "d", "e", "f"],
])
def test_invalid_preloads_stop_before_model(tmp_path, monkeypatch, skills):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    _install(tmp_path, "reports", "x" * 12_001)
    _install(tmp_path, "extra", "y" * 12_001)
    messages, failures = _run(monkeypatch, [{"goal": "Review totals", "skills": skills}])
    assert not messages and len(failures) == 1 and "skill" in failures[0].lower()


def test_preload_respects_tool_and_skill_policy(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    _install(tmp_path, "reports", "Review the totals.")
    tasks = [{"goal": "Review totals", "skills": ["reports"]}]
    assert not _run(monkeypatch, tasks, tools=())[0]
    monkeypatch.setattr("tools.skills_tool._is_skill_disabled", lambda *args: True)
    assert not _run(monkeypatch, tasks)[0]


def test_preloads_are_atomic_and_count_only_complete_loads(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    used = []
    monkeypatch.setattr("tools.skill_usage.bump_use", lambda name, **kw: used.append(name))
    _install(tmp_path, "reports", "a" * 12_000)
    _install(tmp_path, "extra", "b" * 12_000)
    tasks = [
        {"goal": "Missing dependency", "skills": ["reports", "absent"]},
        {"goal": "Combined review", "skills": ["extra", "reports"]},
    ]
    messages, failures = _run(monkeypatch, tasks)
    assert len(failures) == 1 and "unavailable" in failures[0]
    (message,) = messages
    assert message.index("b" * 12_000) < message.index("a" * 12_000)
    assert used == ["extra", "reports"]
