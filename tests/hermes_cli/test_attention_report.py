"""Operator-only, local attention checks."""

import json

from hermes_cli.attention import render
from hermes_constants import get_hermes_home


def test_report_names_oversized_skills_without_showing_private_payloads():
    home = get_hermes_home()
    report = home / "logs" / "curator" / "20261212-010101"
    report.mkdir(parents=True)
    (home / "skills").mkdir(exist_ok=True)
    (home / "skills" / ".curator_state").write_text(json.dumps({"last_report_path": str(report)}))
    (report / "run.json").write_text(json.dumps({"curation_metrics": {"skills": [
        {"skill": "example-local", "body_chars": 48411, "open_conflicts": 1}]}}))
    cache = home / "plugin-update-checks"
    cache.mkdir(exist_ok=True)
    (cache / "auto-apply.json").write_text('{"private-plugin":["failed","v2"]}')
    output = render(["all"])
    assert "unresolved questions" in output and "24,000" in output and "Plugin updates" in output
    assert "private-" not in output
    assert "example-local" in output and "48,411" in output and "1 skills" not in output


def test_revision_distinguishes_skipped_inputs_from_failure():
    root = get_hermes_home() / "skills"
    root.mkdir(exist_ok=True)

    def review(summary):
        state = {"last_run_summary": "auto: no changes; llm: skipped (consolidation off); revision: " + summary}
        (root / ".curator_state").write_text(json.dumps(state))
        return {row["id"]: row["message"] for row in json.loads(render(["--json"]))}.get("revision")

    skipped = review("alpha: no change; skipped beta: references over the 120,000-character budget; 2 more skipped")
    assert "skipped beta" in skipped and "references" in skipped and "120,000" in skipped
    assert "2 more" in skipped and "failed" not in skipped
    assert "failed" in review("revision failed")
    assert "approval policy" in review("beta: skill write blocked by approval policy")
    assert review("failed-checks: no change") is None
    assert "private" not in review("skipped private/path: invalid or unreadable skill body")


def test_stale_preview_omits_pinned_skills_and_unsafe_names(monkeypatch):
    from tools import skill_usage

    rows = [{"name": name, "state": "stale", "use_count": 1, "provenance": "agent"}
            for name in ("alpha", "beta", "private\ntext", "x" * 512)]
    rows.append({"name": "pinned", "state": "stale", "pinned": True})
    monkeypatch.setattr(skill_usage, "curated_report", lambda: rows)
    message = next(row["message"] for row in json.loads(render(["--json"])) if row["id"] == "stale")
    assert "4 stale skills" in message and "alpha" in message and "beta" in message
    assert "private" not in message and "pinned" not in message and len(message) <= 145


def test_stale_adopted_skill_needs_archive_review_until_first_use():
    from tools import skill_usage

    skill = get_hermes_home() / "skills" / "rare-method"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: rare-method\ndescription: Example\n---\nInstructions")
    assert skill_usage.adopt_skill("rare-method")[0]
    skill_usage.set_state("rare-method", "stale")
    items = {r["id"]: r for r in json.loads(render(["--json"]))}
    assert "stale" not in items
    assert "rare-method" in items["archive-review"]["message"]
    assert items["archive-review"]["command"] == "hermes curator status"
    skill_usage.bump_use("rare-method")
    assert "archive-review" not in {r["id"] for r in json.loads(render(["--json"]))}


def test_exclusion_removes_the_reminder_without_adoption():
    from tools import skill_usage

    skill = get_hermes_home() / "skills" / "example-local"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: example-local\ndescription: Example\n---\nInstructions")
    assert "adopt --all-unmanaged --dry-run" in render([])
    assert skill_usage.exclude_skill("example-local")[0]
    assert "adopt --all-unmanaged" not in render([])
    assert not skill_usage.is_curator_managed("example-local")


def test_memory_overlap_requires_active_proposals_on_the_same_entry():
    from approval import write_approval
    from tools.memory_tool import MemoryStore

    store = MemoryStore()
    store.load_from_disk()
    entry = "Atlas private setting is blue."
    for target in ("memory", "user"):
        assert store.add(target, entry)["success"]

    def propose(target, color):
        write_approval.stage_write("memory", {
            "action": "patch", "target": target, "matched_entry": entry,
            "old_text": "blue", "content": color,
        }, summary="private", origin="background_review")

    propose("memory", "red")
    propose("user", "green")
    assert "overlap" not in render(["all"])
    propose("memory", "orange")
    report = render(["all"])
    assert "2 overlapping proposals" in report and "private" not in report
    assert store.patch("memory", "blue", "white")["success"]
    assert "overlap" not in render(["all"])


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
