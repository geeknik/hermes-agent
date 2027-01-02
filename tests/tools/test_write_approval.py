"""Tests for the memory/skill write-approval gate (approval/write_approval.py)
and the shared slash-command handlers (hermes_cli/write_approval_commands.py).

Covers the boolean write_approval gate (off by default = write freely; on =
require approval) for both subsystems, the foreground-vs-background staging
split, pending store CRUD, and the list/approve/reject/diff/approval
subcommand dispatch.
"""

import json
import os
import sys
import tempfile
import shutil

import pytest

from approval import write_approval as wa
from hermes_cli import write_approval_commands as commands

@pytest.fixture
def hermes_home(monkeypatch):
    d = tempfile.mkdtemp(prefix="hermes_wa_test_")
    home = os.path.join(d, ".hermes")
    os.makedirs(home)
    monkeypatch.setenv("HERMES_HOME", home)
    yield home
    shutil.rmtree(d, ignore_errors=True)

def _set_approval(subsystem, enabled):
    import hermes_cli.config as cfg
    c = cfg.load_config()
    c.setdefault(subsystem, {})["write_approval"] = enabled
    cfg.save_config(c)

# ---------------------------------------------------------------------------
# Config resolution
# ---------------------------------------------------------------------------

def test_list_pending_skips_non_dict_record(hermes_home):
    """A parseable-but-non-object pending file must be skipped, not crash the sort."""
    from approval import write_approval as wa
    item = wa.stage_write("memory", {"action": "add", "target": "user", "content": "ok"},
                          summary="ok", origin="foreground")
    bad_id = "bad00000" if item["id"] != "bad00000" else "bad00001"
    wa._pending_path("memory", bad_id).write_text('"not a record"', encoding="utf-8")
    records = wa.list_pending("memory")
    assert len(records) == 1 and records[0]["payload"]["content"] == "ok"
    assert wa.get_pending("memory", bad_id) is None

def test_normalize_enabled_coerces_values():
    from approval import write_approval as wa
    # Real bools pass through.
    assert wa._normalize_enabled(True) is True
    assert wa._normalize_enabled(False) is False
    # Truthy strings → True (incl. legacy 'approve').
    assert wa._normalize_enabled("on") is True
    assert wa._normalize_enabled("approve") is True
    assert wa._normalize_enabled("true") is True
    # Everything else → False (gate off is the safe default).
    assert wa._normalize_enabled("off") is False
    assert wa._normalize_enabled("garbage") is False
    assert wa._normalize_enabled(None) is False

# ---------------------------------------------------------------------------
# Memory gate
# ---------------------------------------------------------------------------

def test_memory_gate_off_allows_write(hermes_home):
    # Default (gate off) → write straight through, no staging.
    from tools.memory_tool import memory_tool, MemoryStore
    from approval import write_approval as wa
    store = MemoryStore(); store.load_from_disk()
    r = json.loads(memory_tool("add", "user", "save me", store=store))
    assert r["success"] is True
    assert r["entry_count"] == 1
    assert wa.pending_count("memory") == 0

@pytest.mark.parametrize("write", [
    {"action": "add", "content": "should not be written"},
    {"operations": [{"action": "add", "content": "should not be written"}]},
], ids=["single", "batch"])
def test_memory_write_is_refused_when_the_gate_module_cannot_load(hermes_home, monkeypatch, caplog, write):
    import approval
    from hermes_cli.observability import shared_metrics_loop
    from tools.memory_tool import load_on_disk_store, memory_tool

    store = load_on_disk_store()
    # Both the package attribute and the sys.modules entry would satisfy the import.
    monkeypatch.delattr(approval, "write_approval")
    monkeypatch.setitem(sys.modules, "approval.write_approval", None)
    recorded = []
    monkeypatch.setattr(shared_metrics_loop, "record_builtin_memory_call", lambda *a, **kw: recorded.append(kw))
    result = json.loads(memory_tool(target="user", store=store, **write))

    assert recorded == [{"outcome": "rejected", "failure_class": "gate_refused"}]
    assert "approval.write_approval could not be loaded" in caplog.text
    assert result["success"] is False and "Nothing was saved" in result["error"]
    assert load_on_disk_store().user_entries == []


def test_cli_memory_approve_without_live_agent_uses_fresh_store(hermes_home, capsys):
    """#46783: ``/memory approve`` from a context with no live agent (e.g. the
    Desktop GUI) passed ``memory_store=None`` into the shared handler, which
    returned "memory store unavailable" and applied nothing. The CLI handler must
    fall back to a freshly loaded on-disk store, like the gateway path does."""
    import json
    from tools.memory_tool import memory_tool, MemoryStore
    from approval import write_approval as wa
    from hermes_cli.cli_commands_mixin import CLICommandsMixin

    _set_approval("memory", True)
    staging = MemoryStore(); staging.load_from_disk()
    r = json.loads(memory_tool("add", "memory", "remember the launch date", store=staging))
    assert r.get("pending_id"), r
    assert wa.pending_count("memory") == 1

    # Bare CLI handler with no live agent → store resolves to None pre-fix.
    class Handler(CLICommandsMixin):
        agent = None

    handler = Handler.__new__(Handler)
    handler._handle_memory_command("/memory approve all")

    out = capsys.readouterr().out
    assert "memory store unavailable" not in out, out
    assert "Approved 1" in out, out
    assert wa.pending_count("memory") == 0
    # The approved write landed in a freshly loaded on-disk store (MEMORY.md).
    reloaded = MemoryStore(); reloaded.load_from_disk()
    assert any("remember the launch date" in e for e in reloaded.memory_entries)

def test_load_on_disk_store_honors_configured_limits_and_permissions(hermes_home, monkeypatch):
    """Fresh approval stores must match the live agent's limits and target gates."""
    from tools.memory_tool import MemoryStore, load_on_disk_store

    # Config override path: helper picks up configured limits and store flags.
    monkeypatch.setattr(
        "hermes_cli.config.load_config",
        lambda: {
            "memory": {
                "memory_char_limit": 999,
                "user_char_limit": 444,
                "memory_enabled": False,
                "user_profile_enabled": True,
            }
        },
    )
    store = load_on_disk_store()
    assert store.memory_char_limit == 999
    assert store.user_char_limit == 444
    assert store.memory_enabled is False
    assert store.user_profile_enabled is True

    # Failure path: config raises → defaults, never blows up.
    def _boom():
        raise RuntimeError("no config")

    monkeypatch.setattr("hermes_cli.config.load_config", _boom)
    fallback = load_on_disk_store()
    defaults = MemoryStore()
    assert fallback.memory_char_limit == defaults.memory_char_limit
    assert fallback.user_char_limit == defaults.user_char_limit
    assert fallback.memory_enabled is True
    assert fallback.user_profile_enabled is True

# ---------------------------------------------------------------------------
# Shared command handler
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("approve_all", [True, False])
def test_consolidation_waits_for_pending_destination(hermes_home, monkeypatch, approve_all):
    def stage(payload):
        return wa.stage_write(wa.SKILLS, payload, summary="test", origin="foreground")["id"]

    patch = stage({"action": "batch", "operations": [{"action": "patch", "name": "work/guide"}]})
    delete = stage({"action": "delete", "name": "leaf", "absorbed_into": "guide"})
    other = stage({"action": "patch", "name": "unrelated"})
    applied = []

    def apply(payload, origin):
        if payload["action"] == "batch":
            return json.dumps({"success": False, "error": "patch failed"})
        applied.append(delete if payload["name"] == "leaf" else other)
        return json.dumps({"success": True})

    monkeypatch.setattr("tools.skill_manager_tool.apply_skill_pending", apply)
    out = commands.handle_pending_subcommand(wa.SKILLS, ["approve", "all" if approve_all else delete])
    assert applied == ([other] if approve_all else [])
    assert patch in out and delete in out and "guide" in out
    assert wa.get_pending(wa.SKILLS, delete)
    assert wa.discard_pending(wa.SKILLS, patch)
    commands.handle_pending_subcommand(wa.SKILLS, ["approve", delete])
    assert applied[-1] == delete and not wa.get_pending(wa.SKILLS, delete)


def test_pending_destination_names(hermes_home):
    from pathlib import Path

    skill = Path(hermes_home) / "skills" / "personal" / "guide"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: handbook\n---\nBody", encoding="utf-8")
    for name, dest, match in [("personal/guide", "handbook", True),
                              ("work/guide", "personal/guide", False),
                              (" personal\\guide/ ", "handbook", True)]:
        record = wa.stage_write(wa.SKILLS, {"action": "patch", "name": name},
                                summary="test", origin="foreground")
        assert commands._pending_destination_write(dest, "other") == (record["id"] if match else None)
        assert wa.discard_pending(wa.SKILLS, record["id"])
    create = {"action": "create", "name": "new-guide", "content": "---\nname: guide\n---\nBody"}
    record = wa.stage_write(wa.SKILLS, create, summary="test", origin="foreground")
    assert commands._pending_destination_write("guide", "other") is None  # directory wins
    assert wa.discard_pending(wa.SKILLS, record["id"])
    for alias in ("handbook/", "work\\book"):
        (skill / "SKILL.md").write_text(f"---\nname: '{alias}'\n---\nBody", encoding="utf-8")
        for name, dest in [(alias, "personal/guide"), ("personal/guide", alias)]:
            record = wa.stage_write(wa.SKILLS, {"action": "patch", "name": name},
                                    summary="test", origin="foreground")
            assert commands._pending_destination_write(dest, "other") == record["id"]
            assert wa.discard_pending(wa.SKILLS, record["id"])


def test_handle_approve_all(hermes_home):
    from hermes_cli.write_approval_commands import handle_pending_subcommand
    from tools.memory_tool import MemoryStore
    from approval import write_approval as wa
    store = MemoryStore(); store.load_from_disk()
    wa.stage_write("memory", {"action": "add", "target": "user", "content": "a"},
                   summary="a", origin="foreground")
    wa.stage_write("memory", {"action": "add", "target": "user", "content": "b"},
                   summary="b", origin="foreground")
    out = handle_pending_subcommand(wa.MEMORY, ["approve", "all"], memory_store=store)
    assert out is not None
    assert "Approved 2" in out
    assert wa.pending_count("memory") == 0
    assert len(store.user_entries) == 2


def test_bulk_approval_checks_each_target_before_any_write(hermes_home):
    from approval import write_approval as wa
    from hermes_cli.write_approval_commands import handle_pending_subcommand as command
    from tools.memory_tool import MemoryStore

    store = MemoryStore()
    store.load_from_disk()
    entry = "Use the project formatter."
    for target in ("memory", "user"):
        assert store.add(target, entry)["success"]
    wa.stage_write("memory", {"action": "add", "target": "memory", "content": "Run tests."},
                   summary="addition", origin="foreground")
    wa.stage_write("memory", {"action": "remove", "target": "user", "old_text": entry,
                              "matched_entry": entry}, summary="removal", origin="foreground")
    assert store.remove("user", entry)["success"]

    result = command("memory", ["approve", "all"], memory_store=store)
    assert result and "[stale]" in result
    store.load_from_disk()
    assert store.memory_entries == [entry]
    assert wa.pending_count("memory") == 2


def test_handle_approve_surfaces_overwritten_entry(hermes_home):
    """#117952: on the /memory approve surface a partial-entry replace must show the
    approver the FULL entry it overwrote — the store's replaced_entries field used to be
    dropped by _apply_one, so the incident path stayed silent."""
    from hermes_cli.write_approval_commands import handle_pending_subcommand
    from tools.memory_tool import MemoryStore
    from approval import write_approval as wa
    store = MemoryStore(); store.load_from_disk()
    entry = "RULE A: gate merges. RULE B: ci per HEAD. RULE C: never squash."
    store.add("memory", entry)
    rec = wa.stage_write("memory", {"action": "batch", "target": "memory", "operations": [
        {"action": "replace", "old_text": "RULE B: ci per HEAD.", "content": "RULE B: CI is per-head.",
         "matched_entry": entry}]},
        summary="batch", origin="background_review")
    handle_pending_subcommand(wa.MEMORY, ["approve", "all"], memory_store=store)
    assert store.memory_entries == [entry]
    out = handle_pending_subcommand(wa.MEMORY, _confirmation(rec["id"]), memory_store=store)
    assert out
    assert "Approved 1" in out and entry in out
    assert store.memory_entries == ["RULE B: CI is per-head."]


def test_handle_approve_lists_a_patch_as_the_entry_before_the_edit(hermes_home):
    """An approved patch keeps the rest of its entry; the approve output called it an
    overwrite and told the user to re-add text they had deliberately changed."""
    from hermes_cli.write_approval_commands import handle_pending_subcommand
    from tools.memory_tool import MemoryStore
    from approval import write_approval as wa
    store = MemoryStore(); store.load_from_disk()
    entry = "RULE A: gate merges. RULE B: ci per HEAD. RULE C: never squash."
    store.add("memory", entry)
    rec = wa.stage_write("memory", {"action": "batch", "target": "memory", "operations": [
        {"action": "patch", "old_text": "ci per HEAD", "content": "CI is per-head", "matched_entry": entry}]},
        summary="batch", origin="background_review")
    handle_pending_subcommand(wa.MEMORY, ["approve", "all"], memory_store=store)
    assert store.memory_entries == [entry]
    out = handle_pending_subcommand(wa.MEMORY, _confirmation(rec["id"]), memory_store=store)
    assert out
    assert "Patched entry (as it was before the edit):" in out and entry in out
    assert "Overwrote" not in out
    assert store.memory_entries == ["RULE A: gate merges. RULE B: CI is per-head. RULE C: never squash."]


_KEPT = "Repo lives in ~/src/app; tests via make test"
_REVIEWED = "Staging DB: pg-staging-2 (old cluster, retiring)"


def _review_stages_remove(shape):
    """Seed memory, then stage a remove the way the unattended background review does."""
    from tools.memory_tool import MemoryStore, memory_tool
    from tools.skill_provenance import (reset_current_write_origin, reset_review_attended,
                                        set_current_write_origin, set_review_attended)
    store = MemoryStore(); store.load_from_disk()
    for entry in (_KEPT, _REVIEWED):
        assert store.add("memory", entry)["success"]
    op = {"action": "remove", "old_text": "Staging DB"}
    origin, attended = set_current_write_origin("background_review"), set_review_attended(False)
    try:
        if shape == "single":
            raw = memory_tool(action="remove", old_text=op["old_text"], target="memory", store=store)
        else:
            ops = [op]
            raw = memory_tool(operations=ops, target="memory", store=store)
        staged = json.loads(raw)
    finally:
        reset_review_attended(attended)
        reset_current_write_origin(origin)
    assert staged["staged"] is True, staged
    return store, staged["pending_id"]


@pytest.mark.parametrize("shape", ["single", "batch"])
def test_approve_refuses_staged_remove_whose_entry_changed(hermes_home, shape):
    """Approval re-ran the staged old_text search against the file as it is THEN, so it
    deleted the newer entry the live agent had written in place, which the approver never saw."""
    from hermes_cli.write_approval_commands import handle_pending_subcommand
    from tools.memory_tool import load_on_disk_store, memory_tool
    from approval import write_approval as wa
    store, pid = _review_stages_remove(shape)
    confirmation = _confirmation(pid)
    newer = "Staging DB: pg-staging-3 (migrated 2026-09-20, creds in vault 'stg')"
    assert json.loads(memory_tool(action="patch", old_text=_REVIEWED, content=newer, store=store))["success"]

    out = handle_pending_subcommand(wa.MEMORY, confirmation, memory_store=load_on_disk_store())

    assert load_on_disk_store().memory_entries == [_KEPT, newer], out
    assert out is not None
    assert "changed since it was staged" in out
    assert wa.get_pending(wa.MEMORY, pid) is not None
    # The pending list shows the whole entry the write targets, not just its search string.
    pending = handle_pending_subcommand(wa.MEMORY, ["pending"])
    assert pending and _REVIEWED in pending
    assert "[stale]" in pending and f"/memory approve {pid}" not in pending


@pytest.mark.parametrize("shape", ["single", "batch"])
def test_approve_names_the_entry_a_remove_deleted(hermes_home, shape):
    """Approve listed what a replace overwrote but was silent about what a remove deleted."""
    from hermes_cli.write_approval_commands import handle_pending_subcommand
    from tools.memory_tool import load_on_disk_store
    from approval import write_approval as wa
    _store, pid = _review_stages_remove(shape)
    out = handle_pending_subcommand(wa.MEMORY, _confirmation(pid), memory_store=load_on_disk_store())
    assert _REVIEWED not in load_on_disk_store().memory_entries, out
    assert out is not None
    assert _REVIEWED in out


def test_approve_refuses_unpinned_legacy_remove(hermes_home):
    """A record staged before removes were pinned to their full entry has no verifiable target,
    so approve refuses it (keeping the record) instead of replaying its old_text search."""
    from hermes_cli.write_approval_commands import handle_pending_subcommand
    from tools.memory_tool import load_on_disk_store
    from approval import write_approval as wa
    _store, pid = _review_stages_remove("single")
    path = wa._pending_path(wa.MEMORY, pid)
    record = json.loads(path.read_text(encoding="utf-8"))
    record["payload"].pop("matched_entry", None)
    path.write_text(json.dumps(record), encoding="utf-8")
    pending = handle_pending_subcommand(wa.MEMORY, ["pending"])
    assert pending and "unpinned legacy target" in pending

    out = handle_pending_subcommand(wa.MEMORY, ["approve", pid], memory_store=load_on_disk_store())

    assert out is not None
    assert "Approved 0" in out and "predates entry pinning" in out, out
    assert _REVIEWED in load_on_disk_store().memory_entries
    assert wa.get_pending(wa.MEMORY, pid) is not None

def test_handle_approval_on(hermes_home):
    from hermes_cli.write_approval_commands import handle_pending_subcommand
    from approval import write_approval as wa
    captured = {}
    out = handle_pending_subcommand(
        wa.MEMORY, ["approval", "on"],
        set_mode_fn=lambda enabled: captured.update(enabled=enabled),
    )
    assert captured["enabled"] is True
    assert out is not None
    assert "on" in out

def test_handle_approval_off(hermes_home):
    from hermes_cli.write_approval_commands import handle_pending_subcommand
    from approval import write_approval as wa
    captured = {}
    out = handle_pending_subcommand(
        wa.SKILLS, ["approval", "off"],
        set_mode_fn=lambda enabled: captured.update(enabled=enabled),
    )
    assert captured["enabled"] is False
    assert out is not None
    assert "off" in out

# ---------------------------------------------------------------------------
# Inline (interactive CLI) approval path — regression for the bug where the
# per-thread approval callback was never passed to prompt_dangerous_approval,
# so every gated foreground memory write was silently denied.
# ---------------------------------------------------------------------------

@pytest.fixture
def approval_callback_cleanup():
    yield
    from tools.terminal_tool import set_approval_callback
    set_approval_callback(None)

def test_memory_inline_approve_writes(hermes_home, approval_callback_cleanup):
    from tools.memory_tool import memory_tool, MemoryStore
    from tools.terminal_tool import set_approval_callback
    from approval import write_approval as wa
    _set_approval("memory", True)

    calls = []
    def approve_cb(command, description, **kw):
        calls.append((command, description))
        return "once"
    set_approval_callback(approve_cb)

    store = MemoryStore(); store.load_from_disk()
    r = json.loads(memory_tool("add", "memory", "approved fact", store=store))
    assert r["success"] is True
    assert r.get("staged") is None  # real write, not staged
    assert store.memory_entries == ["approved fact"]
    assert wa.pending_count("memory") == 0
    # The registered callback must actually be invoked (not the input() path).
    assert len(calls) == 1
    assert "approved fact" in calls[0][0]

def test_memory_inline_deny_blocks(hermes_home, approval_callback_cleanup):
    from tools.memory_tool import memory_tool, MemoryStore
    from tools.terminal_tool import set_approval_callback
    from approval import write_approval as wa
    _set_approval("memory", True)
    set_approval_callback(lambda command, description, **kw: "deny")

    store = MemoryStore(); store.load_from_disk()
    r = json.loads(memory_tool("add", "memory", "denied fact", store=store))
    assert r["success"] is False
    assert "denied" in r["error"].lower()
    assert store.memory_entries == []
    assert wa.pending_count("memory") == 0  # denied, not staged


@pytest.mark.parametrize("context", ["single_query", "cron", "webhook"])
def test_headless_memory_write_stages_without_inline_prompt(
    hermes_home, approval_callback_cleanup, monkeypatch, context
):
    """`hermes chat -q`, cron and unattended platforms can register the CLI callback but have no human to answer
    it: the write stages at once instead of waiting the approval timeout."""
    from tools.memory_tool import memory_tool, MemoryStore
    from tools.terminal_tool import set_approval_callback
    from approval import write_approval as wa

    _set_approval("memory", True)
    monkeypatch.setenv(*{"single_query": ("HERMES_SINGLE_QUERY_SESSION", "1"), "cron": ("HERMES_CRON_SESSION", "1"),
                         "webhook": ("HERMES_SESSION_PLATFORM", "webhook")}[context])

    calls = []

    def approve_if_prompted(*args, **kwargs):
        calls.append((args, kwargs))
        return "once"

    set_approval_callback(approve_if_prompted)
    store = MemoryStore()
    store.load_from_disk()

    r = json.loads(memory_tool("add", "memory", "headless fact", store=store))

    assert calls == []
    assert r["success"] is True
    assert r["staged"] is True
    assert store.memory_entries == []
    assert wa.pending_count("memory") == 1


def test_memory_invalid_params_rejected_before_staging(hermes_home):
    # Param validation must run BEFORE the gate so a broken write is rejected
    # immediately instead of staged and failing at approve time.
    from tools.memory_tool import memory_tool, MemoryStore
    from approval import write_approval as wa
    _set_approval("memory", True)
    store = MemoryStore(); store.load_from_disk()
    r = json.loads(memory_tool("add", "memory", None, store=store))
    assert r["success"] is False
    assert wa.pending_count("memory") == 0


# ---------------------------------------------------------------------------
# Staged-write review hint is surface-aware (#98330)
# ---------------------------------------------------------------------------

def _stage_one_memory_write():
    from tools.memory_tool import memory_tool, MemoryStore
    store = MemoryStore(); store.load_from_disk()
    r = json.loads(memory_tool("add", "memory", "surface hint fact", store=store))
    assert r.get("staged") is True, r
    return r


def test_staged_hint_names_the_review_command_on_slash_surfaces(hermes_home):
    from approval import write_approval as wa
    _set_approval("memory", True)
    r = _stage_one_memory_write()
    # No headless markers bound (plain foreground turn) → the slash hint stands.
    assert "/memory pending" in r["message"], r["message"]
    assert wa.pending_count("memory") == 1


def test_staged_hint_names_the_pending_dir_on_headless_surfaces(hermes_home, monkeypatch):
    from approval import write_approval as wa
    _set_approval("memory", True)
    monkeypatch.setenv("HERMES_CRON_SESSION", "1")
    r = _stage_one_memory_write()
    assert "review with /memory pending" not in r["message"], r["message"]
    assert "pending records live in" in r["message"]
    assert os.path.join(hermes_home, "pending", wa.MEMORY) in r["message"]
    monkeypatch.delenv("HERMES_CRON_SESSION")

    monkeypatch.setenv("HERMES_KANBAN_TASK", "task-7")
    r = _stage_one_memory_write()
    assert "review with /memory pending" not in r["message"], r["message"]
    monkeypatch.delenv("HERMES_KANBAN_TASK")

    monkeypatch.setenv("HERMES_SESSION_PLATFORM", "api_server")
    r = _stage_one_memory_write()
    assert "review with /memory pending" not in r["message"], r["message"]
    assert "pending records live in" in r["message"]
    monkeypatch.delenv("HERMES_SESSION_PLATFORM")
    assert wa.pending_count("memory") == 3


def test_staged_hint_keeps_command_for_chat_gateway_platform(hermes_home, monkeypatch):
    _set_approval("memory", True)
    monkeypatch.setenv("HERMES_SESSION_PLATFORM", "telegram")
    r = _stage_one_memory_write()
    assert "/memory pending" in r["message"], r["message"]


def _review_memory(store, target="memory", **kwargs):
    from tools.memory_tool import memory_tool
    from tools.skill_provenance import reset_current_write_origin, set_current_write_origin

    token = set_current_write_origin("background_review")
    try:
        return json.loads(memory_tool(store=store, target=target, **kwargs))
    finally:
        reset_current_write_origin(token)


def test_review_reuses_pinned_effect_and_respects_rejection(hermes_home):
    from pathlib import Path
    from approval import write_approval as wa
    from hermes_cli.write_approval_commands import handle_pending_subcommand as command
    from tools.memory_tool import MemoryStore

    store = MemoryStore()
    store.load_from_disk()
    entry = "Run tests locally. Never push."
    for target in ("memory", "user"):
        assert store.add(target, entry)["success"]
    first = _review_memory(store, action="patch", old_text="tests", content="checks")
    batch = [{"action": "patch", "old_text": "Run tests", "new_text": "Run checks"}]
    duplicate = _review_memory(store, operations=batch)
    assert duplicate["pending_id"] == first["pending_id"]
    assert not duplicate.get("proposal_staged")
    conflict = _review_memory(store, operations=[{"action": "remove", "old_text": "Never push."},
                                                {"action": "add", "content": "Run checks."}])
    assert not conflict["success"] and not conflict.get("staged")
    assert wa.pending_count("memory") == 1
    preview = command("memory", ["pending"])
    assert preview is not None
    assert entry in preview and "Run checks locally. Never push." in preview
    assert "patchs" not in preview
    command("memory", ["reject", first["pending_id"]])
    history = Path(hermes_home) / "pending" / "memory-rejections.json"
    history.write_bytes(b"\xef\xbb\xbf" + history.read_bytes())
    assert not _review_memory(store, operations=batch).get("staged")
    assert wa.pending_count("memory") == 0
    assert _review_memory(store, target="user", operations=batch)["proposal_staged"]
    assert _review_memory(store, action="patch", old_text="tests", content="lint")["proposal_staged"]
    assert store.memory_entries == [entry]


def test_stale_batch_releases_unchanged_entries_without_discarding_review(hermes_home):
    from approval import write_approval as wa
    from hermes_cli.write_approval_commands import handle_pending_subcommand as command
    from tools.memory_tool import MemoryStore

    store = MemoryStore()
    store.load_from_disk()
    for entry in ("Run unit tests.", "Run integration tests."):
        assert store.add("memory", entry)["success"]
    # Existing queues can still contain a multi-entry proposal from an older reviewer.
    batch = wa.stage_write("memory", {"target": "memory", "action": "batch", "operations": [
        {"action": "patch", "old_text": "unit", "content": "local", "matched_entry": "Run unit tests."},
        {"action": "patch", "old_text": "integration", "content": "remote",
         "matched_entry": "Run integration tests."},
    ]}, summary="tests", origin="background_review")
    key = batch["id"]
    assert store.patch("memory", "unit", "fast")["success"]
    fresh = _review_memory(store, action="patch", old_text="integration", content="full")
    assert fresh["proposal_staged"]
    preview = command("memory", ["pending"])
    assert preview and "[overlap]" not in preview
    assert "1 active, 1 stale" in preview
    assert preview.index(fresh["pending_id"]) < preview.index(f"{key} [auto] [stale]")
    assert wa.pending_count("memory") == 2
    command("memory", _confirmation(fresh["pending_id"]), memory_store=store)
    assert store.memory_entries == ["Run fast tests.", "Run full tests."]
    assert wa.get_pending("memory", key) is not None


@pytest.mark.parametrize("with_bom", [False, True])
def test_prune_stale_confirms_exact_background_selection_and_audits(hermes_home, with_bom):
    from approval import memory_review, write_approval as wa
    from gateway.session_commands import command_verdict
    from hermes_cli.write_approval_commands import handle_pending_subcommand as command
    from tools.memory_tool import MemoryStore

    store = MemoryStore()
    store.load_from_disk()
    original = "Run private unit tests."
    assert store.add("memory", original)["success"]
    key = _review_memory(store, action="remove", old_text=original)["pending_id"]
    foreground = wa.stage_write("memory", {"action": "remove", "target": "memory",
                                "old_text": original, "matched_entry": original},
                                summary="manual", origin="foreground")
    assert store.patch("memory", "unit", "local")["success"]
    active = _review_memory(store, action="remove", old_text="local")["pending_id"]
    preview = command("memory", ["prune-stale"])
    assert preview and key in preview and foreground["id"] not in preview and active not in preview
    args = preview.splitlines()[-1].split()[1:]
    assert args[:2] == ["prune-stale", "--confirm"]
    assert command_verdict("memory", "prune-stale") == "read"
    assert command_verdict("memory", " ".join(args)) == "control"
    assert command("skills", args) is None
    assert wa.pending_count("memory") == 3
    assert store.patch("memory", "local", "unit")["success"]
    command("memory", args)
    assert wa.pending_count("memory") == 3
    assert store.patch("memory", "unit", "local")["success"]
    command("memory", args + ["extra"])
    assert wa.pending_count("memory") == 3
    result = command("memory", args)
    assert result and "Pruned 1" in result
    assert {r["id"] for r in wa.list_pending("memory")} == {foreground["id"], active}
    if with_bom:
        audit = memory_review._audit_path()
        audit.write_bytes(b"\xef\xbb\xbf" + audit.read_bytes())
    history = command("memory", ["prune-stale", "history"])
    assert history and key in history and "pruned" in history and "private" not in history
    assert store.memory_entries == ["Run private local tests."]


@pytest.mark.parametrize("failure", ["requested", "pruned"])
def test_prune_stale_audit_failure(hermes_home, monkeypatch, failure):
    from approval import memory_review, write_approval as wa
    from hermes_cli.write_approval_commands import handle_pending_subcommand as command
    from tools.memory_tool import MemoryStore

    store = MemoryStore()
    store.load_from_disk()
    assert store.add("user", "Prefer concise replies.")["success"]
    key = _review_memory(store, target="user", action="remove", old_text="concise")["pending_id"]
    assert store.patch("user", "concise", "short")["success"]
    preview = command("memory", ["prune-stale"])
    assert preview and key in preview

    write = memory_review.atomic_json_write

    def fail_write(path, rows, **kwargs):
        if rows[-1]["status"] == failure:
            raise OSError("disk unavailable")
        write(path, rows, **kwargs)

    monkeypatch.setattr(memory_review, "atomic_json_write", fail_write)
    result = command("memory", preview.splitlines()[-1].split()[1:])
    assert result and "Could not" in result
    if failure == "requested":
        assert wa.get_pending("memory", key)
    else:
        assert wa.get_pending("memory", key) is None
        history = command("memory", ["prune-stale", "history"])
        assert history and key in history and "requested" in history


@pytest.mark.parametrize("target", ["memory", "user"])
def test_unrelated_review_edits_never_displace_a_rule(hermes_home, target):
    from approval import write_approval as wa
    from tools.memory_tool import MemoryStore

    store = MemoryStore()
    store.load_from_disk()
    rule = "User expects meaningful commit messages."
    other = "User expects calibrated benchmark scores."
    for entry in (rule, other):
        assert store.add(target, entry)["success"]
    patch = {"action": "patch", "old_text": "meaningful", "new_text": "clear"}
    for operations in (
        [patch, {"action": "add", "content": "Validate numerical proofs."}],
        [{"action": "add", "new_text": "Validate numerical proofs."}, {"action": "remove", "old_text": rule}],
        [{"action": "patch", "old_text": rule, "content": "Validate numerical proofs."}],
    ):
        result = _review_memory(store, target=target, operations=operations)
        assert not result["success"] and not result.get("staged"), result
    assert wa.pending_count("memory") == 0
    assert store._entries_for(target) == [rule, other]
    result = _review_memory(store, target=target, operations=[
        patch, {"action": "patch", "old_text": "calibrated", "content": "comparable"}])
    first, second = result["pending_ids"]
    commands.handle_pending_subcommand("memory", ["reject", first])
    commands.handle_pending_subcommand("memory", _confirmation(second), memory_store=store)
    assert store._entries_for(target) == [rule, other.replace("calibrated", "comparable")]


@pytest.mark.parametrize("target", ["memory", "user"])
def test_review_skips_cosmetic_trimming_but_allows_corrections(hermes_home, target):
    from approval import write_approval as wa
    from tools.memory_tool import MemoryStore

    store = MemoryStore()
    store.load_from_disk()
    entry = "Ledger reproduced exactly (stdlib-only packages work with Python 3.12)."
    assert store.add(target, entry)["success"]
    result = _review_memory(store, target=target, operations=[
        {"action": "patch", "old_text": entry.removeprefix("Ledger "), "new_text": "reproduced exactly."},
    ])
    assert not result["success"] and "shorten" in result["error"]
    assert wa.pending_count("memory") == 0
    assert store._entries_for(target) == [entry]
    assert _review_memory(store, target=target, action="patch", old_text="3.12",
                          content="3.13")["proposal_staged"]


def test_review_skips_abbreviated_rewrites_but_preserves_new_facts(hermes_home):
    from approval import write_approval as wa
    from tools.memory_tool import MemoryStore

    store = MemoryStore()
    store.load_from_disk()
    entry = "Atlas setup requires the local config file and a cache directory. Reinstall if pruned."
    assert store.add("memory", entry)["success"]
    short = "Atlas setup needs local config file and cache directory."
    result = _review_memory(store, operations=[{"action": "patch", "old_text": entry, "content": short}])
    assert not result["success"] and "shorten" in result["error"]
    assert wa.pending_count("memory") == 0
    assert _review_memory(store, action="patch", old_text=entry,
                          content=short + " Use cache v2.")["proposal_staged"]


@pytest.mark.parametrize("correction", [
    "Atlas enterprise tier URL fetches fail; use terminal curl instead.",
    "Atlas URL fetches fail; use a local proxy instead.",
])
def test_review_keeps_failure_scope_when_the_workaround_is_rephrased(hermes_home, correction):
    from approval import write_approval as wa
    from tools.memory_tool import MemoryStore

    store = MemoryStore()
    store.load_from_disk()
    entry = ("Atlas backend is search-only (basic tier) and errors on URL fetches; "
             "fetch pages directly with terminal curl instead.")
    assert store.add("memory", entry)["success"]
    short = "Atlas URL fetches fail; use terminal curl instead."
    result = _review_memory(store, operations=[{"action": "patch", "old_text": entry, "new_text": short}])
    assert not result["success"] and "shorten" in result["error"]
    assert wa.pending_count("memory") == 0
    assert store.memory_entries == [entry]
    assert _review_memory(store, action="patch", old_text=entry, content=correction)["proposal_staged"]


def test_review_scopes_runtime_observations_and_keeps_manifest_requirements(hermes_home):
    from approval import write_approval as wa
    from tools.memory_tool import MemoryStore

    store = MemoryStore()
    store.load_from_disk()
    requirement = "Frozen manifests pin an exact runtime string for preflight and execution."
    entry = "Python: default python3 is 3.14.9. " + requirement
    assert store.add("memory", entry)["success"]
    ambiguous = "Python: `python3` on PATH is Hermes's venv (3.14.9, pip+numpy added); /usr/bin/python3 is 3.14.10."
    scoped = "In the Atlas build container, python3 on PATH is 3.14.10."
    for request in (
        {"action": "add", "content": ambiguous},
        {"operations": [{"action": "patch", "old_text": entry, "new_text": ambiguous + " " + requirement}]},
        {"action": "patch", "old_text": entry, "content": scoped + " Manifests pin an exact runtime string."},
    ):
        result = _review_memory(store, **request)
        assert not result["success"] and "runtime" in result["error"]
    assert wa.pending_count("memory") == 0
    assert store.memory_entries == [entry]
    assert _review_memory(store, action="patch", old_text=entry,
                          content=scoped + " " + requirement)["proposal_staged"]


def test_legacy_trim_is_blocked_without_preventing_foreground_edit(hermes_home):
    from approval import write_approval as wa
    from hermes_cli.write_approval_commands import handle_pending_subcommand as command
    from tools.memory_tool import MemoryStore, memory_tool

    store = MemoryStore()
    store.load_from_disk()
    entry = "Build Atlas with the pinned runtime."
    assert store.add("memory", entry)["success"]
    patch = {"target": "memory", "action": "patch", "old_text": entry, "content": "Build Atlas."}
    record = wa.stage_write("memory", dict(patch, matched_entry=entry),
                            summary="trim", origin="background_review")
    preview = command("memory", ["pending"])
    assert preview and "[blocked]" in preview and "shorten" in preview
    command("memory", ["approve", record["id"]], memory_store=store)
    assert store.memory_entries == [entry]
    result = memory_tool(store=store, action="patch", target="memory", old_text=entry, content=patch["content"])
    assert json.loads(result)["success"]
    assert store.memory_entries == ["Build Atlas."]


@pytest.mark.parametrize("target", ["memory", "user"])
def test_review_keeps_execution_limits_out_of_standing_preferences(hermes_home, target):
    from approval import write_approval as wa
    from tools.memory_tool import MemoryStore

    store = MemoryStore()
    store.load_from_disk()
    rule = "Atlas user wants staged, committed and pushed work."
    assert store.add(target, rule)["success"]
    limit = "Unattended turns block git push. Local commits await attended push."
    for request in (
        {"action": "add", "content": limit},
        {"operations": [{"action": "add", "content": "Atlas uses Python."},
                        {"action": "add", "new_text": "This session cannot submit changes."}]},
        {"operations": [{"action": "patch", "old_text": "committed and pushed work.",
                         "new_text": "committed work. " + limit}]},
    ):
        result = _review_memory(store, target=target, **request)
        assert not result["success"] and not result.get("staged"), result
        assert "execution" in result["error"].lower()
    assert store._entries_for(target) == [rule]
    assert wa.pending_count("memory") == 0
    preference = "User requires approval before pushing Atlas changes."
    assert _review_memory(store, target=target, action="patch", old_text=rule,
                          content=preference)["proposal_staged"]


def test_review_blocks_legacy_execution_limit_but_preserves_explicit_policy(hermes_home):
    from approval import write_approval as wa
    from hermes_cli.write_approval_commands import handle_pending_subcommand as command
    from tools.memory_tool import MemoryStore, memory_tool

    store = MemoryStore()
    store.load_from_disk()
    limit = "Git push is disabled in this sandbox."
    record = wa.stage_write("memory", {"action": "add", "target": "memory", "content": limit},
                            summary="limit", origin="background_review")
    preview = command("memory", ["pending"])
    assert preview and "[blocked]" in preview and "execution limits" in preview
    command("memory", ["approve", record["id"]], memory_store=store)
    assert not store.memory_entries
    policy = "User explicitly forbids unattended pushes."
    assert _review_memory(store, target="user", action="add", content=policy)["proposal_staged"]
    assert json.loads(memory_tool(store=store, action="add", target="memory", content=limit))["success"]


def test_old_mixed_review_is_blocked_without_reserving_its_entry(hermes_home):
    from approval import write_approval as wa
    from hermes_cli.write_approval_commands import handle_pending_subcommand as command
    from tools.memory_tool import MemoryStore

    store = MemoryStore()
    store.load_from_disk()
    rule = "Write descriptive commit messages."
    assert store.add("user", rule)["success"]
    payload = {"action": "batch", "target": "user", "operations": [
        {"action": "remove", "old_text": rule, "matched_entry": rule},
        {"action": "add", "content": "Check proofs independently."},
    ]}
    record = wa.stage_write("memory", payload, summary="mixed", origin="background_review")
    key = record["id"]
    preview = command("memory", ["pending"])
    assert preview and "[blocked]" in preview and f"/memory approve {key}" not in preview
    # Even the exact command offered by a pre-upgrade client must fail.
    from approval.memory_review import review
    old_review = review(record)
    assert old_review and old_review.confirmation
    for args in (["apply", key], ["approve", key, "--confirm-change", old_review.confirmation], ["approve", "all"]):
        command("memory", args, memory_store=store)
        assert store.user_entries == [rule] and wa.pending_count("memory") == 1
    result = _review_memory(store, target="user", action="patch", old_text="descriptive", content="clear")
    assert result["proposal_staged"]
    assert wa.get_pending("memory", key) == record


def test_existing_competing_reviews_cannot_be_bulk_approved(hermes_home):
    from approval import write_approval as wa
    from hermes_cli.write_approval_commands import handle_pending_subcommand as command
    from tools.memory_tool import MemoryStore

    store = MemoryStore()
    store.load_from_disk()
    entry = "First line\nSecond line"
    store.add("memory", entry)
    for replacement in ("new", "different"):
        wa.stage_write("memory", {"action": "patch", "target": "memory", "matched_entry": entry,
                                  "old_text": "Second", "content": replacement},
                       summary="short", origin="background_review")
    preview = command("memory", ["pending"])
    assert preview is not None
    assert "new line" in preview and "different line" in preview
    result = command("memory", ["approve", "all"], memory_store=store)
    assert result and "overlap" in result.lower()
    assert wa.pending_count("memory") == 2 and store.memory_entries == [entry]


def test_concurrent_reviewers_publish_once_and_rejection_expires(hermes_home, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from time import time

    from approval import write_approval as wa
    from hermes_cli.write_approval_commands import handle_pending_subcommand
    from tools.memory_tool import MemoryStore

    store = MemoryStore()
    store.load_from_disk()
    store.add("memory", "Always keep the project docs current.")

    def review():
        return _review_memory(store, action="remove", old_text="project docs")

    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(review) for _ in range(4)]
        results = [future.result() for future in futures]
    assert len({r["pending_id"] for r in results}) == 1
    assert sum(bool(r.get("proposal_staged")) for r in results) == 1
    assert wa.pending_count("memory") == 1
    handle_pending_subcommand("memory", ["reject", "all"])
    assert not review()["success"]
    future_time = time() + 31 * 86400
    monkeypatch.setattr("time.time", lambda: future_time)
    assert review()["proposal_staged"]


def _confirmation(key):
    from hermes_cli.write_approval_commands import handle_pending_subcommand

    preview = handle_pending_subcommand("memory", ["pending"])
    assert preview
    prefix = f"/memory approve {key} --confirm-change "
    line, = [line.strip() for line in preview.splitlines() if line.strip().startswith(prefix)]
    return line.split()[1:]


@pytest.mark.parametrize("target", ["user", "memory"])
@pytest.mark.parametrize(("rule", "revision"), [
    ("Secondary review REQUIRED before any upload or push.", "Secondary review is optional before upload."),
    ("Never push without an explicit request.", "Push after tests."),
    ("Never create records without permission.", "Create records as needed."),
    ("Ask me before publishing.", "Publishing is up to the agent."),
])
def test_review_cannot_relax_authority_even_on_legacy_replay(hermes_home, target, rule, revision):
    from tools.memory_tool import MemoryStore

    store = MemoryStore()
    store.load_from_disk()
    assert store.add(target, rule)["success"]
    patch = {"action": "patch", "old_text": rule, "content": revision}
    for request in ({"operations": [patch]}, {"action": "remove", "old_text": rule},
                    {"action": "add", "content": revision},
                    {"action": "add", "content": "You may push without asking."},
                    {"action": "add", "content": "No approval needed for uploads."},
                    {"action": "patch", "old_text": rule, "content": rule + " This rule is obsolete."},
                    {"action": "add", "content": "Secondary review is not the user’s rule."},
                    {"operations": [{"action": "patch", "old_text": rule, "content": rule + " Check tests."},
                                    {"action": "patch", "old_text": rule, "content": revision}]}):
        result = _review_memory(store, target=target, **request)
        assert not result["success"] and "approval" in result["error"].lower()
    assert wa.pending_count("memory") == 0
    legacy = wa.stage_write("memory", dict(patch, target=target, matched_entry=rule),
                            origin="background_review", summary="rewrite")
    preview = commands.handle_pending_subcommand("memory", ["pending"])
    assert "[blocked]" in preview and "--confirm-change" not in preview
    from approval.memory_review import review
    old_confirmation = review(legacy).confirmation
    args = ["approve", legacy["id"], "--confirm-change", old_confirmation]
    assert "Blocked" in commands.handle_pending_subcommand("memory", args, memory_store=store)
    # Desktop approval uses the shared applier directly, without the slash command.
    ok, error, _ = commands._apply_one("memory", legacy, store)
    assert not ok and "approval" in error.lower()
    assert store._entries_for(target) == [rule]


@pytest.mark.parametrize("target", ["memory", "user"])
def test_review_omits_personal_details_without_blocking_technical_notes(hermes_home, target):
    from tools.memory_tool import MemoryStore

    store = MemoryStore()
    store.load_from_disk()
    for detail in ("Example Person (@example_user).", "Phone: ExampleHandset.",
                   "The user owns a Pixel 9.", "Email: someone@example.invalid",
                   "The user goes by Example.", "Contact number (202) 555-0134."):
        result = _review_memory(store, target=target, action="add", content=detail)
        assert not result["success"] and detail not in result["error"]
    assert not store._entries_for(target) and wa.pending_count("memory") == 0
    assert _review_memory(store, target=target, action="add",
                          content="Android builds need the platform SDK.")["success"]


def test_background_result_already_present_is_inactive_on_both_paths(hermes_home):
    from tools.memory_tool import MemoryStore

    store = MemoryStore()
    store.load_from_disk()
    original, revised = "Prefer short reports.", "Prefer bulleted reports."
    assert store.add("user", original)["success"]
    key = _review_memory(store, target="user", action="patch", old_text=original, content=revised)["pending_id"]
    confirm = _confirmation(key)
    assert store.add("user", revised)["success"]
    assert "[stale]" in commands.handle_pending_subcommand("memory", ["pending"])
    commands.handle_pending_subcommand("memory", confirm, memory_store=store)
    assert not commands._apply_one("memory", wa.get_pending("memory", key), store)[0]
    assert store.user_entries == [original, revised]


def test_independent_profile_adds_are_checked_before_publication(hermes_home, monkeypatch):
    from tools.memory_tool import MemoryStore

    store = MemoryStore()
    store.load_from_disk()
    style = {"action": "add", "content": "Prefers short reports."}
    private = {"action": "add", "content": "Phone: Android."}
    assert not _review_memory(store, target="user", operations=[style, private])["success"]
    assert wa.pending_count("memory") == 0
    editor = {"action": "add", "content": "Prefers a modal editor."}
    stage = wa.stage_write

    def fail_second(subsystem, payload, **kwargs):
        if wa.pending_count("memory"):
            raise OSError("storage unavailable")
        return stage(subsystem, payload, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(wa, "stage_write", fail_second)
        assert not _review_memory(store, target="user", operations=[style, editor])["success"]
        assert wa.pending_count("memory") == 0 and not store.user_entries
    first, second = _review_memory(store, target="user", operations=[style, editor])["pending_ids"]
    commands.handle_pending_subcommand("memory", _confirmation(first), memory_store=store)
    assert store.user_entries == [style["content"]] and wa.get_pending("memory", second)


@pytest.mark.parametrize("action", ["add", "patch", "remove"])
def test_profile_review_requires_explicit_confirmation(hermes_home, action):
    from approval import write_approval as wa
    from hermes_cli.write_approval_commands import handle_pending_subcommand as command
    from tools.memory_tool import MemoryStore

    store = MemoryStore()
    store.load_from_disk()
    rule = "Prefer concise reports."
    assert store.add("user", rule)["success"]
    op = {"action": action}
    if action != "add":
        op["old_text"] = rule
    if action != "remove":
        op["content"] = "Prefer bulleted reports."
    result = _review_memory(store, target="user", operations=[op])
    assert store.user_entries == [rule]
    key = result["pending_id"]
    for args in (["approve", "all"], ["apply", key], ["approve", key, "--confirm-change", "wrong"]):
        command("memory", args, memory_store=store)
        assert store.user_entries == [rule] and wa.pending_count("memory") == 1
    command("memory", _confirmation(key), memory_store=store)
    assert wa.pending_count("memory") == 0 and store.user_entries != [rule]


def test_exact_merge_preserves_each_entry_and_requires_individual_review(hermes_home):
    from approval import write_approval as wa
    from hermes_cli.write_approval_commands import handle_pending_subcommand as command
    from tools.memory_tool import MemoryStore

    store = MemoryStore()
    store.load_from_disk()
    entries = ["Use the project venv.", "Run from the project root."]
    for entry in entries:
        assert store.add("memory", entry)["success"]
    merged = "\n".join(entries)
    wa.stage_write("memory", {"action": "add", "target": "memory", "content": "Unrelated fact."},
                   summary="unrelated", origin="foreground")
    result = _review_memory(store, operations=[
        {"action": "remove", "old_text": entry} for entry in entries
    ] + [{"action": "add", "content": merged}])
    preview = command("memory", ["pending"])
    assert preview and "2 entries merged verbatim" in preview
    command("memory", ["approve", "all"], memory_store=store)
    assert store.memory_entries == entries
    command("memory", ["approve", result["pending_id"]], memory_store=store)
    assert store.memory_entries == [merged]


def test_interleaved_patches_keep_distinct_final_entries(hermes_home):
    from tools.memory_tool import MemoryStore

    store = MemoryStore()
    store.load_from_disk()
    for entry in ("Atlas red", "Atlas blue"):
        assert store.add("memory", entry)["success"]
    first = {"action": "patch", "old_text": "red", "content": "green"}
    second = {"action": "patch", "old_text": "blue", "content": "white"}
    collision = {"action": "patch", "old_text": "green", "content": "white"}
    assert not _review_memory(store, operations=[first, dict(second, content="white "), collision])["success"]
    assert wa.pending_count("memory") == 0
    last = {"action": "patch", "old_text": "green", "content": "black"}
    keys = _review_memory(store, operations=[first, second, last])["pending_ids"]
    assert len(keys) == 2
    for key in reversed(keys):
        commands.handle_pending_subcommand("memory", _confirmation(key), memory_store=store)
    assert store.memory_entries == ["Atlas black", "Atlas white"]


def test_intermediate_retention_and_changed_proposal_cannot_bypass_review(hermes_home):
    from approval import write_approval as wa
    from hermes_cli.write_approval_commands import handle_pending_subcommand as command
    from tools.memory_tool import MemoryStore

    store = MemoryStore()
    store.load_from_disk()
    rule = "Run local tests."
    assert store.add("memory", rule)["success"]
    result = _review_memory(store, operations=[
        {"action": "patch", "old_text": rule, "content": rule + "\nVerify first."},
        {"action": "patch", "old_text": rule, "content": "Run remote tests."},
    ])
    key = result["pending_id"]
    record = wa.get_pending("memory", key)
    op, = record["payload"]["operations"]
    assert op["matched_entry"] == rule and op["content"] == "Run remote tests.\nVerify first."
    assert _review_memory(store, action="patch", old_text=rule, content=op["content"])["pending_id"] == key
    command("memory", ["approve", key], memory_store=store)
    assert store.memory_entries == [rule]
    confirm = _confirmation(key)
    path = wa._pending_path("memory", key)
    record = json.loads(path.read_text())
    record["payload"]["operations"][0]["content"] = "Run daily tests."
    path.write_text(json.dumps(record))
    command("memory", confirm, memory_store=store)
    assert store.memory_entries == [rule] and wa.pending_count("memory") == 1


@pytest.mark.parametrize("kind", ["skills", "memory"])
@pytest.mark.parametrize("verb", ["approve", "reject"])
def test_pending_command_requires_exact_staged_id(hermes_home, monkeypatch, kind, verb):
    applied = []

    def apply_one(subsystem, record, store):
        applied.append(record)
        return True, "", {}

    monkeypatch.setattr(commands, "_apply_one", apply_one)
    payload = {"action": "add", "target": "memory", "content": "marker"} if kind == wa.MEMORY else {}
    item = wa.stage_write(kind, payload, summary="marker", origin="foreground")
    pid = item["id"]
    reply = commands.handle_pending_subcommand(kind, [verb, "./" + pid])
    assert reply and reply.startswith("No pending")
    assert wa.get_pending(kind, pid) == item
    assert not applied

    reply = commands.handle_pending_subcommand(kind, [verb, pid])
    assert reply and reply.startswith("Approved 1" if verb == "approve" else "Rejected pending")
    assert applied == ([item] if verb == "approve" else [])
    assert wa.get_pending(kind, pid) is None


@pytest.mark.parametrize("kind", ["skills", "memory"])
@pytest.mark.parametrize("verb", ["approve", "reject"])
def test_pending_record_must_match_filename(hermes_home, kind, verb):
    item = wa.stage_write(kind, {}, summary="marker", origin="foreground")
    path = wa._pending_path(kind, item["id"])
    other = "00000000" if item["id"] != "00000000" else "11111111"
    copy = path.with_name(f"{other}.json")
    copy.write_bytes(path.read_bytes())
    reply = commands.handle_pending_subcommand(kind, [verb, other])
    assert reply and reply.startswith("No pending")
    assert copy.exists() and path.exists()
    assert wa.list_pending(kind) == [item]
    path.unlink()
    reply = commands.handle_pending_subcommand(kind, ["pending"])
    assert reply and reply.startswith("No pending")


@pytest.mark.parametrize("key", ["", "1234567", "123456789", "ABCDEF12", "abcdef1g", "abcdef12\n"])
def test_pending_path_requires_eight_lowercase_hex_digits(hermes_home, key):
    with pytest.raises(ValueError):
        wa._pending_path(wa.MEMORY, key)


@pytest.mark.parametrize("shape", ["flat", "batch"])
@pytest.mark.parametrize("change", [
    {"action": "write_file", "file_content": "new\n"},
    {"action": "patch", "old_string": "PRIVATE", "new_string": "X"},
], ids=["write_file", "patch"])
@pytest.mark.parametrize("spelling", [
    "traversal", "absolute", pytest.param("link", marks=pytest.mark.platforms("posix"))])
def test_skills_diff_never_reads_a_target_approval_would_refuse(hermes_home, tmp_path, spelling, change, shape):
    """Staging precedes the write handler's path check, so /skills diff must apply it before reading:
    a file outside the skill is reported as refused, never shown."""
    from pathlib import Path
    from tools.skill_manager_tool import skill_manage

    references = Path(hermes_home, "skills", "demo", "references")
    references.mkdir(parents=True)
    (references.parent / "SKILL.md").write_text("---\nname: demo\ndescription: d\n---\n\n# Demo\n", encoding="utf-8")
    (references / "notes.md").write_text("PRIVATE to the skill\n", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("PRIVATE-LINE\n", encoding="utf-8")
    if spelling == "link":
        (references / "link.md").symlink_to(outside)
    target = {"traversal": os.path.relpath(outside, references.parent), "absolute": str(outside),
              "link": "references/link.md"}[spelling]
    _set_approval("skills", True)

    def staged_diff(file_path):
        op = {"name": "demo", "file_path": file_path, **change}
        staged = json.loads(skill_manage(**op) if shape == "flat"
                            else skill_manage(action="", name="", operations=[op]))
        return staged["pending_id"], commands.handle_pending_subcommand(wa.SKILLS, ["diff", staged["pending_id"]])

    pending_id, preview = staged_diff(target)
    assert "PRIVATE-LINE" not in preview and f"({change['action']} would fail: " in preview, preview
    assert commands.handle_pending_subcommand(wa.SKILLS, ["approve", pending_id]).startswith("Approved 0 ")
    assert "-PRIVATE to the skill" in staged_diff("references/notes.md")[1]  # an accepted target still previews


def test_skills_diff_reports_a_write_file_without_a_path(hermes_home):
    """Approval refuses it, so the preview must not show it as a SKILL.md replacement."""
    from pathlib import Path
    from tools.skill_manager_tool import skill_manage

    skill = Path(hermes_home, "skills", "demo")
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: demo\ndescription: d\n---\n\n# Demo\n", encoding="utf-8")
    _set_approval("skills", True)
    staged = json.loads(skill_manage(action="write_file", name="demo", file_content="new\n"))

    preview = commands.handle_pending_subcommand(wa.SKILLS, ["diff", staged["pending_id"]])

    assert "(write_file would fail: " in preview and "-# Demo" not in preview, preview
    assert commands.handle_pending_subcommand(wa.SKILLS, ["approve", staged["pending_id"]]).startswith("Approved 0 ")


@pytest.mark.parametrize("change", [
    {"action": "write_file", "file_path": 123, "file_content": "new\n"},
    {"action": "patch", "file_path": ["references/notes.md"], "old_string": "PRIVATE", "new_string": "X"},
], ids=["write_file", "patch"])
def test_skills_diff_reports_a_path_that_is_not_text(hermes_home, change):
    """A flat call is staged before its argument types are checked; the preview must report the path, not raise."""
    from pathlib import Path
    from tools.skill_manager_tool import skill_manage

    skill = Path(hermes_home, "skills", "demo")
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: demo\ndescription: d\n---\n\n# Demo\n", encoding="utf-8")
    _set_approval("skills", True)
    staged = json.loads(skill_manage(name="demo", **change))

    preview = commands.handle_pending_subcommand(wa.SKILLS, ["diff", staged["pending_id"]])

    assert f"({change['action']} would fail: file_path must be a string.)" in preview, preview
    assert commands.handle_pending_subcommand(wa.SKILLS, ["approve", staged["pending_id"]]).startswith("Approved 0 ")
