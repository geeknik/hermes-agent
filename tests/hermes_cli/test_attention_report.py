"""Operator-only, local attention checks."""

import json

from hermes_cli.attention import render
from hermes_constants import get_hermes_home


def test_report_and_plugin_problems_use_only_counts():
    home = get_hermes_home()
    report = home / "logs" / "curator" / "20261212-010101"
    report.mkdir(parents=True)
    (home / "skills").mkdir(exist_ok=True)
    (home / "skills" / ".curator_state").write_text(json.dumps({"last_report_path": str(report)}))
    (report / "run.json").write_text(json.dumps({"curation_metrics": {"skills": [
        {"skill": "private-skill", "body_chars": 24001, "open_conflicts": 1}]}}))
    cache = home / "plugin-update-checks"
    cache.mkdir(exist_ok=True)
    (cache / "auto-apply.json").write_text('{"private-plugin":["failed","v2"]}')
    output = render(["all"])
    assert "unresolved questions" in output and "24,000" in output and "Plugin updates" in output
    assert "private-" not in output


def test_exclusion_removes_the_reminder_without_adoption():
    from tools import skill_usage

    skill = get_hermes_home() / "skills" / "example-local"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: example-local\ndescription: Example\n---\nInstructions")
    assert "adopt --all-unmanaged --dry-run" in render([])
    assert skill_usage.exclude_skill("example-local")[0]
    assert "adopt --all-unmanaged" not in render([])
    assert not skill_usage.is_curator_managed("example-local")


def test_profile_local_report_never_displays_or_applies_pending_payloads():
    home = get_hermes_home()
    queue = home / "pending" / "memory"
    queue.mkdir(parents=True, exist_ok=True)
    proposal = queue / "abc12345.json"
    proposal.write_text('{"summary":"private content"}')
    (home / "gateway_state.json").write_text('{"gateway_state":"draining","restart_requested":true}')
    report = render(["--json"])
    items = {row["id"]: row for row in json.loads(report)}
    assert items["memory"]["command"] == "/memory pending"
    assert items["restart"]["command"] == "hermes gateway status"
    assert "private content" not in report and "abc12345" not in report
    assert proposal.read_text() == '{"summary":"private content"}'


def test_malformed_gateway_snapshot_does_not_hide_pending_skill():
    home = get_hermes_home()
    (home / "gateway_state.json").write_text("[")
    queue = home / "pending" / "skills"
    queue.mkdir(parents=True, exist_ok=True)
    (queue / "bad.json").write_text("{}")
    report = render([])
    assert "/skills pending" in report
    assert "gateway-check" in report
