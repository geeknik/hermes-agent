"""Regression tests for curator skill activity timestamps."""

import importlib
from datetime import datetime, timedelta, timezone, UTC
from pathlib import Path

import pytest


def _write_skill(skills_dir: Path, name: str) -> None:
    skill_dir = skills_dir / name
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: test skill\n---\n\n# {name}\n",
        encoding="utf-8",
    )


@pytest.fixture
def curator_modules(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    (home / "skills").mkdir(parents=True)
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)

    from tools import skill_usage
    from agent import curator

    importlib.reload(skill_usage)
    importlib.reload(curator)
    return home, skill_usage, curator


def test_recent_view_activity_prevents_false_stale_transition(curator_modules, monkeypatch):
    home, skill_usage, curator = curator_modules
    skills_dir = home / "skills"
    _write_skill(skills_dir, "recently-viewed")

    now = datetime(2026, 4, 30, tzinfo=UTC)
    created_at = (now - timedelta(days=60)).isoformat()
    last_viewed_at = (now - timedelta(days=1)).isoformat()
    skill_usage.save_usage({
        "recently-viewed": {
            "created_at": created_at,
            "last_viewed_at": last_viewed_at,
            "view_count": 1,
            "state": "active",
        }
    })
    monkeypatch.setattr(curator, "get_stale_after_days", lambda: 30)
    monkeypatch.setattr(curator, "get_archive_after_days", lambda: 90)

    counts = curator.apply_automatic_transitions(now=now)

    assert counts["marked_stale"] == 0
    assert skill_usage.get_record("recently-viewed")["state"] == "active"


def test_research_retention_uses_category_or_exact_configured_name(curator_modules, monkeypatch):
    home, usage, curator = curator_modules
    monkeypatch.setattr(curator, "_load_config", lambda: {
        "research_skills": ["special"], "stale_after_days": 30, "archive_after_days": 90,
    })
    start = datetime.now(UTC)
    for name in ("nested", "special", "special-other"):
        _write_skill(home / "skills" / ("research" if name == "nested" else "general"), name)
        usage.record_created(name, agent_created=True)
    assert curator.apply_automatic_transitions(now=start + timedelta(days=31))["marked_stale"] == 1
    counts = curator.apply_automatic_transitions(now=start + timedelta(days=91))
    assert counts["archived"] == 1 and counts["marked_stale"] == 2
    assert usage.get_record("special-other")["state"] == "archived"
    assert curator.apply_automatic_transitions(now=start + timedelta(days=366))["archived"] == 2


def test_never_used_adopted_and_legacy_skills_require_review(curator_modules):
    home, usage, curator = curator_modules
    for name in ("adopted", "legacy", "used"):
        _write_skill(home / "skills", name)
        assert usage.adopt_skill(name)[0]
    data = usage.load_usage()
    data["legacy"].pop("adopted", None)
    data["used"]["use_count"] = 1
    usage.save_usage(data)
    counts = curator.apply_automatic_transitions(now=datetime.now(UTC) + timedelta(days=400))
    assert counts["archived"] == 1 and counts["marked_stale"] == 2
    assert usage.get_record("used")["state"] == "archived"
    assert usage.archive_skill("adopted")[0]
