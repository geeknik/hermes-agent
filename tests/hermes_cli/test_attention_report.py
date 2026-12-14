"""Operator-only, local attention checks."""

import json

from hermes_cli.attention import render
from hermes_constants import get_hermes_home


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
