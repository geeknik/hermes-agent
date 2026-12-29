"""Tests for `hermes curator status` output.

Covers:
- y0shualee's "least recently active" semantic (view/patch/use all count as activity).
- The most-used / least-used rankings by activity_count so users can see which
  skills actually get exercised.
"""

from __future__ import annotations

import io
import json
from argparse import Namespace
from contextlib import redirect_stdout
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest


@pytest.fixture
def curator_status_env(tmp_path, monkeypatch):
    """Isolated HERMES_HOME with real agent-created skills on disk."""
    home = tmp_path / ".hermes"
    skills = home / "skills"
    skills.mkdir(parents=True)
    (home / "logs").mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)

    import importlib
    from tools import skill_usage
    importlib.reload(skill_usage)
    from agent import curator
    importlib.reload(curator)
    from hermes_cli import curator as curator_cli
    importlib.reload(curator_cli)

    def _write_skill(name: str) -> None:
        d = skills / name
        d.mkdir()
        (d / "SKILL.md").write_text(
            "---\n"
            f"name: {name}\n"
            "description: test\n"
            "version: 1.0.0\n"
            "metadata:\n"
            "  hermes:\n"
            "    agent_created: true\n"
            "---\n"
            f"# {name}\n"
        )

    return {
        "home": home,
        "skills": skills,
        "make_skill": _write_skill,
        "skill_usage": skill_usage,
        "curator_cli": curator_cli,
    }


# ---------------------------------------------------------------------------
# Unmanaged blind spot + adopt verb
# ---------------------------------------------------------------------------


def test_list_unmanaged_itemizes_and_explains(curator_status_env):
    """`status` gives the count; this gives the names plus WHY each is
    unmanaged, so the user can decide what to adopt."""
    env = curator_status_env
    env["make_skill"]("legacy-one")
    env["make_skill"]("managed-one")
    env["skill_usage"].mark_agent_created("managed-one")

    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = env["curator_cli"]._cmd_list_unmanaged(Namespace())
    out = buf.getvalue()

    assert rc == 0
    assert "legacy-one" in out
    assert "managed-one" not in out
    assert "no marker" in out or "created_by:null" in out
    assert "curator adopt" in out


def test_curator_exclusions_persist_across_bulk_adoption(curator_status_env, capsys):
    env = curator_status_env
    usage, run = env["skill_usage"], env["curator_cli"].cli_main
    for name in ("personal", "legacy", "automatic", "bundled"):
        env["make_skill"](name)
    (env["skills"] / ".bundled_manifest").write_text("bundled:abc\n", encoding="utf-8")
    usage.record_created("automatic", agent_created=True)
    usage.record_created("personal", agent_created=False)
    assert usage.is_curator_managed("automatic")
    assert run(["exclude", "personal"]) == 0
    assert run(["exclude", "automatic"]) == 1
    assert run(["exclude", "bundled"]) == 1
    assert run(["list-unmanaged"]) == 0
    assert "excluded" in capsys.readouterr().out

    from hermes_cli.attention.enrollment import unmanaged

    assert unmanaged() == ["legacy"]
    assert run(["adopt", "--all-unmanaged", "--dry-run"]) == 0
    preview = capsys.readouterr().out
    assert "legacy" in preview and "personal" not in preview
    assert "hermes curator exclude NAME" in preview and "hermes curator adopt --all-unmanaged" in preview
    assert run(["adopt", "--all-unmanaged", "--yes"]) == 0
    assert usage.is_curator_managed("legacy")
    assert not usage.is_curator_managed("personal")
    assert unmanaged() == []
    assert run(["adopt", "personal"]) == 0
    assert usage.is_curator_managed("personal")


def test_bulk_prune_respects_review_and_research_even_with_yes(curator_status_env, capsys):
    env = curator_status_env
    usage, run = env["skill_usage"], env["curator_cli"].cli_main
    for name in ("untried", "research-method", "ordinary"):
        env["make_skill"](name)
    (env["skills"] / "research").mkdir()
    (env["skills"] / "research-method").rename(env["skills"] / "research" / "research-method")
    assert run(["adopt", "--all-unmanaged", "--yes"]) == 0
    rows = usage.load_usage()
    old = (datetime.now(UTC) - timedelta(days=400)).isoformat()
    rows["untried"].update(created_at=old, state="stale")
    for name in ("research-method", "ordinary"):
        rows[name].update(use_count=1, last_used_at=(datetime.now(UTC) - timedelta(days=100)).isoformat())
    assert usage.save_usage(rows)
    capsys.readouterr()
    assert run(["status"]) == 0
    assert "Archive review required (1): untried" in capsys.readouterr().out
    assert run(["prune", "--days", "1", "--yes"]) == 0
    assert set(usage.list_archived_skill_names()) == {"ordinary"}
    assert run(["archive", "untried"]) == 0
    assert set(usage.list_archived_skill_names()) == {"ordinary", "untried"}


def test_bulk_adoption_rechecks_exclusions_after_confirmation(curator_status_env, monkeypatch):
    env = curator_status_env
    env["make_skill"]("retained")
    run = env["curator_cli"].cli_main

    def confirm(prompt):
        assert run(["exclude", "retained"]) == 0
        return "yes"

    monkeypatch.setattr("builtins.input", confirm)
    assert run(["adopt", "--all-unmanaged"]) == 1
    assert not env["skill_usage"].is_curator_managed("retained")


def test_project_state_requires_current_evidence_and_stays_outside_skill(curator_status_env, capsys):
    from agent.curator_revision import record_observation

    env = curator_status_env
    name = "local-reporting"
    env["make_skill"](name)
    env["skill_usage"].mark_agent_created(name)
    skill = env["skills"] / name / "SKILL.md"
    original = skill.read_bytes()

    def capture(line, evidence):
        final = json.dumps({"observation": {"skill": name, "snapshot": line}})
        return record_observation(final, "session", evidence)

    assert not capture("Work stopped.", [("user", "Work stopped."), ("user", "Check the next report.")])
    assert not capture("Work stopped.", [("user", "Do not stop. Work stopped. is an example only.")])
    assert not capture("Score: 87%", [
        ("user", "Measure the new result."),
        ("tool", json.dumps({"exit_code": 1, "output": "Score: 87%"})),
    ])
    token = f"Incumbent: ghp_{'x' * 36}"
    assert not capture(token, [("user", token)])
    assert not capture("Incumbent: /absolute/private/path", [("user", "Incumbent: /absolute/private/path")])
    assert capture("Incumbent: build-v4", [("user", "Incumbent: build-v4")])
    assert capture("Work stopped.", [("user", "Work stopped.")])
    assert not capture("Work stopped.", [("user", "Work stopped.")])
    assert capture("Score: 87%", [
        ("user", "Measure the new result."),
        ("tool", json.dumps({"exit_code": 0, "output": "Build completed.\nScore: 87%\n"})),
    ])

    root = env["home"] / ".curator_revisions"
    path = root / "project-state.json"
    rows = json.loads(path.read_text(encoding="utf-8"))["snapshots"]
    assert [(row["field"], row["value"], row["source"]) for row in rows] == [
        ("score", "87%", "tool"), ("status", "stopped", "user"), ("incumbent", "build-v4", "user"),
    ]
    for row in rows:
        assert set(row) == {"skill", "field", "value", "source", "as_of", "expires_at"}
        assert row["skill"] == name
        assert datetime.fromisoformat(row["expires_at"]) - datetime.fromisoformat(row["as_of"]) == timedelta(days=30)
    assert skill.read_bytes() == original
    assert not (root / "inbox.json").exists()
    assert env["curator_cli"]._cmd_status(Namespace()) == 0
    output = capsys.readouterr().out
    assert str(path) in output and "3 unexpired snapshot(s)" in output
    assert "87%" not in output and "build-v4" not in output


def test_expired_project_state_is_hidden_and_pruned_on_real_run(curator_status_env, capsys):
    from agent import curator
    from agent.curator_revision import record_observation

    env = curator_status_env
    name = "local-reporting"
    env["make_skill"](name)
    env["skill_usage"].mark_agent_created(name)
    line = "Status: paused"
    final = json.dumps({"observation": {"skill": name, "snapshot": line}})
    assert record_observation(final, "session", [("user", line)])
    path = env["home"] / ".curator_revisions" / "project-state.json"
    stored = json.loads(path.read_text(encoding="utf-8"))
    expired = datetime(2020, 2, 1, tzinfo=UTC)
    stored["snapshots"][0].update(as_of=(expired - timedelta(days=30)).isoformat(), expires_at=expired.isoformat())
    path.write_text(json.dumps(stored), encoding="utf-8")

    assert env["curator_cli"]._cmd_status(Namespace()) == 0
    assert "project state" not in capsys.readouterr().out
    curator.run_curator_review(synchronous=True, dry_run=True, consolidate=False)
    assert json.loads(path.read_text(encoding="utf-8")) == stored
    curator.run_curator_review(synchronous=True, consolidate=False)
    assert json.loads(path.read_text(encoding="utf-8")) == {"snapshots": []}


def test_archive_status_and_skill_discovery_round_trip(curator_status_env, capsys):
    from agent.curator_revision import record_observation
    from agent.prompt_builder import build_skills_system_prompt
    from tools.skills_tool import skill_view

    env = curator_status_env
    name = "curator-roundtrip-skill"
    env["make_skill"](name)
    env["skill_usage"].mark_agent_created(name)
    cli = env["curator_cli"]
    args = Namespace(skill=name)
    skill = env["skills"] / name / "SKILL.md"
    original = skill.read_bytes()

    assert name in build_skills_system_prompt(skills_dir_override=env["skills"])
    assert json.loads(skill_view(name, preprocess=False))["success"]
    line = "Work stopped."
    final = json.dumps({"observation": {"skill": name, "snapshot": line}})
    result = json.dumps({"exit_code": 0, "output": line})
    assert record_observation(final, "tool-session", [("user", "Check the status."), ("tool", result)])
    assert cli._cmd_status(Namespace()) == 0
    assert "work closure:" not in capsys.readouterr().out
    assert record_observation(final, "user-session", [("user", line)])
    assert cli._cmd_status(Namespace()) == 0
    assert f"hermes curator archive {name}" in capsys.readouterr().out
    assert name in build_skills_system_prompt(skills_dir_override=env["skills"])
    assert cli._cmd_archive(args) == 0
    archive = env["skills"] / ".archive"
    (archive / "empty-dir").mkdir()
    (archive / "legacy-category").mkdir()
    (archive / name).rename(archive / "legacy-category" / name)
    capsys.readouterr()
    assert name not in build_skills_system_prompt(skills_dir_override=env["skills"])
    assert not json.loads(skill_view(name, preprocess=False))["success"]
    assert cli._cmd_status(Namespace()) == 0
    assert "archived skill packages: 1" in capsys.readouterr().out
    assert cli._cmd_list_archived(Namespace()) == 0
    assert capsys.readouterr().out.strip() == name

    assert cli._cmd_restore(args) == 0
    assert skill.read_bytes() == original
    assert name in build_skills_system_prompt(skills_dir_override=env["skills"])
    assert json.loads(skill_view(name, preprocess=False))["success"]
    capsys.readouterr()
    assert cli._cmd_status(Namespace()) == 0
    output = capsys.readouterr().out
    assert "archived skill packages: 0" in output
    assert "work closure:" not in output


@pytest.mark.parametrize("legacy_alias", [False, True])
def test_restore_starts_a_new_inactivity_window(curator_status_env, capsys, legacy_alias):
    from agent import curator

    env = curator_status_env
    name = "old-restored-skill"
    env["make_skill"](name)
    usage = env["skill_usage"]
    prior = (datetime.now(UTC) - timedelta(days=100)).isoformat()
    assert usage.save_usage({name: {
        "created_by": "agent", "created_at": prior, "last_used_at": prior, "use_count": 3,
    }})
    assert usage.archive_skill(name)[0]
    label = name
    if legacy_alias:
        label = "old-skill-folder"
        archive = env["skills"] / ".archive"
        (archive / name).rename(archive / label)
    assert env["curator_cli"]._cmd_restore(Namespace(skill=label)) == 0

    assert curator.apply_automatic_transitions()["archived"] == 0
    capsys.readouterr()
    assert env["curator_cli"]._cmd_prune(Namespace(days=1, dry_run=True)) == 0
    assert "nothing to prune" in capsys.readouterr().out

    restored = usage.get_record(name)
    assert restored["state"] == "active"
    assert restored["created_at"] == prior and restored["last_used_at"] == prior
    assert restored["use_count"] == 3
    next_cutoff = datetime.fromisoformat(restored["restored_at"]) + timedelta(days=curator.get_archive_after_days() + 1)
    assert curator.apply_automatic_transitions(now=next_cutoff)["archived"] == 1


def _bulk_adopt(env) -> tuple[int, str]:
    out = io.StringIO()
    with redirect_stdout(out):
        code = env["curator_cli"]._cmd_adopt(Namespace(skill=[], all_unmanaged=True, dry_run=False, yes=False))
    return code, out.getvalue()


def test_bulk_adopt_reads_each_skill_a_fixed_number_of_times(curator_status_env, monkeypatch):
    env, usage = curator_status_env, curator_status_env["skill_usage"]
    monkeypatch.setattr(env["curator_cli"], "_confirm", lambda *a, **k: True)
    reads = []
    real = usage.read_skill_name
    monkeypatch.setattr(usage, "read_skill_name", lambda p, fallback: reads.append(p) or real(p, fallback))
    names = [f"skill-{i:02d}" for i in range(24)]
    for name in names:
        env["make_skill"](name)
    code, out = _bulk_adopt(env)
    assert code == 0 and "adopted 24/24" in out
    assert all(usage.is_curator_managed(n) for n in names)
    assert 0 < len(reads) <= 6 * len(names)


@pytest.mark.parametrize("owner", ["hub", "bundled", "deleted"])
def test_bulk_adopt_rechecks_ownership_after_the_prompt(curator_status_env, monkeypatch, owner):
    """The list is built before the confirmation prompt; a skill that gains an owner (or goes away)
    while the user is reading it must still be refused."""
    import json
    import shutil
    env, skills = curator_status_env, curator_status_env["skills"]
    for name in ("mine", "taken"):
        env["make_skill"](name)

    def _confirm(*a, **k):
        if owner == "hub":
            (skills / ".hub").mkdir()
            (skills / ".hub" / "lock.json").write_text(json.dumps({"installed": {"taken": {}}}), encoding="utf-8")
        elif owner == "bundled":
            (skills / ".bundled_manifest").write_text("taken:abc\n", encoding="utf-8")
        else:
            shutil.rmtree(skills / "taken")
        return True

    monkeypatch.setattr(env["curator_cli"], "_confirm", _confirm)
    code, out = _bulk_adopt(env)
    assert code == 1 and "adopted 1/2" in out
    assert env["skill_usage"].is_curator_managed("mine")
    assert "taken" not in env["skill_usage"].load_usage()


def test_bulk_adopt_leaves_a_damaged_sidecar_alone(curator_status_env, monkeypatch):
    env = curator_status_env
    monkeypatch.setattr(env["curator_cli"], "_confirm", lambda *a, **k: True)
    env["make_skill"]("mine")
    sidecar = env["skills"] / ".usage.json"
    sidecar.write_text("{broken", encoding="utf-8")
    code, out = _bulk_adopt(env)
    assert code == 1 and "could not mark 'mine'" in out
    assert sidecar.read_text(encoding="utf-8") == "{broken"
