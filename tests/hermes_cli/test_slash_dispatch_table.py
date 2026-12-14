"""Slash-command dispatch semantics in cli.HermesCLI.

The pre-dispatch side effects (pre_command hook, pending-resume reset,
unknown-command fallthrough) and return semantics must hold.
"""
from unittest.mock import MagicMock, patch

from cli import HermesCLI


def _cli():
    c = HermesCLI.__new__(HermesCLI)
    c._pending_resume_sessions = ["x"]
    c.session_id = "s1"
    c.config = {}
    return c


def test_dispatch_return_semantics_and_side_effects():
    c = _cli()
    with patch.object(HermesCLI, "_toggle_yolo", return_value=None) as m, \
            patch("hermes_cli.plugins.fire_pre_command_hook") as hook:
        assert c.process_command("/yolo") is True
        m.assert_called_once_with()
        hook.assert_called_once()
        assert hook.call_args.kwargs["command"] == "yolo"
    assert c._pending_resume_sessions is None  # non-resume command disarms it

    c = _cli()
    with patch.object(HermesCLI, "_handle_resume_command") as m:
        assert c.process_command("/resume 2") is True
        m.assert_called_once_with("/resume 2")
    assert c._pending_resume_sessions == ["x"]

    c = _cli()
    assert c.process_command("/exit") is False
    c = _cli()
    with patch.object(HermesCLI, "_handle_handoff_command", return_value=False):
        assert c.process_command("/handoff telegram") is False
    with patch.object(HermesCLI, "_handle_handoff_command", return_value=True):
        assert c.process_command("/handoff telegram") is True
    with patch.object(HermesCLI, "_handle_update_command", return_value=True):
        assert c.process_command("/update") is False
    with patch.object(HermesCLI, "_handle_update_command", return_value=False):
        assert c.process_command("/update") is True


def test_attention_stays_local_and_preserves_item_ids():
    from hermes_cli.commands import GATEWAY_KNOWN_COMMANDS, resolve_command

    assert resolve_command("attention").cli_only
    assert "attention" not in GATEWAY_KNOWN_COMMANDS
    c = _cli()
    c._console_print = MagicMock()
    with patch("hermes_cli.attention.render", return_value="Item [pending]") as render:
        assert c.process_command("/attention snooze AbC") is True
        render.assert_called_once_with(["snooze", "AbC"])
        c._console_print.assert_called_once_with("Item [pending]", markup=False)
        assert c.process_command('/attention ignore "broken') is True
        assert render.call_count == 1


def test_interactive_attention_skips_resumes_and_empty_reports():
    c = _cli()
    c._console_print = MagicMock()
    with patch("hermes_cli.attention.startup", side_effect=["", "Check /attention"]) as startup:
        c._resumed = True
        c._show_attention_notice()
        startup.assert_not_called()
        c._resumed = False
        c._show_attention_notice()
        c._console_print.assert_not_called()
        c._show_attention_notice()
        c._console_print.assert_called_once_with("Check /attention", markup=False)


def test_unknown_command_falls_through():
    c = _cli()
    c._console_print = MagicMock()
    with patch.object(HermesCLI, "_process_unregistered_slash", return_value=True) as m:
        assert c.process_command("/definitely-not-a-command x") is True
        m.assert_called_once_with("/definitely-not-a-command x", "/definitely-not-a-command x")
