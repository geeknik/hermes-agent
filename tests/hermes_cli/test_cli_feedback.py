"""Exercise the classic terminal's actual dispatch, compositor and plugin boundary."""

import asyncio
import sys
from unittest.mock import Mock

import pytest
from prompt_toolkit.application import Application
from prompt_toolkit.application.current import set_app
from prompt_toolkit.input import DummyInput
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.key_binding.key_processor import KeyPress
from prompt_toolkit.keys import Keys
from prompt_toolkit.output import DummyOutput
from prompt_toolkit.widgets import TextArea

from hermes_cli import plugins
from hermes_cli.cli_loops_mixin import AutomaticPrompt, SubmittedPrompt
from hermes_cli.cli_tui.feedback import TurnFeedback
from hermes_constants import get_hermes_home
from plugins.experience_ledger import ledger, register
from tests.hermes_cli.test_cli_interrupt_ack_race import _make_cli
from tests.plugins.test_experience_feedback import _complete, _hooks


@pytest.fixture
def terminal(monkeypatch):
    monkeypatch.setenv("HERMES_DEFER_AGENT_STARTUP", "1")
    cli = _make_cli()
    cli._tui_init_run_state()
    kb = cli._tui_build_key_bindings()
    for stream in (sys.stdin, sys.stdout):
        monkeypatch.setattr(stream, "isatty", lambda: True)
    layout, _ = cli._tui_build_layout(kb)
    app = Application(layout=layout, key_bindings=kb, input=DummyInput(), output=DummyOutput())
    app.reset()
    tasks = asyncio.Queue()
    cli._app = app
    # Only synchronize feedback. The real key processor also schedules unrelated
    # completions, history suggestions and escape-sequence timers.
    update = cli._turn_feedback._update

    async def track(*args):
        tasks.put_nowait(asyncio.current_task())
        await update(*args)

    monkeypatch.setattr(cli._turn_feedback, "_update", track)
    assert cli._turn_feedback.widget in layout.container.children

    def finish(**kw):
        cli._agent_running = cli._interactive_turn = False

    monkeypatch.setattr(cli, "_tui_after_turn", finish)
    return cli, kb, tasks


def _dispatch(cli, message=SubmittedPrompt("edit"), outcome="done"):
    cli._app.loop = asyncio.get_running_loop()

    def chat(text, **kw):
        assert text == message
        cli._program_turn_outcome = (outcome, "")
        if outcome == "done":
            _complete(_hooks(), session=cli.session_id)

    cli.chat = Mock(side_effect=chat)
    cli._tui_process_one_input(message)


def _active(kb, key):
    return [binding for binding in kb.get_bindings_for_keys((key,)) if binding.filter()]


def _press(app, key):
    with set_app(app):
        app.key_processor.feed(KeyPress(key))
        app.key_processor.process_keys()


@pytest.mark.asyncio
@pytest.mark.parametrize(("key", "expected"), [(Keys.F2, "verified"), (Keys.F3, "needs_correction"),
                                               (Keys.F4, "rejected")])
async def test_keyboard_records_one_rating_on_the_displayed_turn(terminal, monkeypatch, key, expected):
    cli, kb, tasks = terminal
    manager = plugins.PluginManager()
    ctx = plugins.PluginContext(plugins.PluginManifest(name="experience_ledger"), manager)
    register(ctx)
    monkeypatch.setattr(plugins, "invoke_hook", manager.invoke_hook)
    _dispatch(cli)
    await (await asyncio.wait_for(tasks.get(), 2))
    widget = cli._turn_feedback.widget
    assert widget.filter() and "F2 Verified" in widget.content.content.text()
    cli._approval_state = {"pending": True}
    assert not _active(kb, key)
    cli._approval_state = None
    _press(cli._app, key)
    assert not _active(kb, key)
    await (await asyncio.wait_for(tasks.get(), 2))
    assert "saved locally" in widget.content.content.text()
    with ledger.database(get_hermes_home()) as conn:
        assert [row[0] for row in conn.execute("SELECT verdict FROM turns")] == [expected]
    assert cli._pending_input.empty()
    cli.chat.assert_called_once()


@pytest.mark.asyncio
async def test_typeahead_preserves_numeric_chat_input(terminal, monkeypatch):
    cli, kb, tasks = terminal
    hook = Mock(return_value=[{"token": "a" * 32, "number": 1}])
    monkeypatch.setattr(plugins, "invoke_hook", hook)
    _dispatch(cli)
    poll = await asyncio.wait_for(tasks.get(), 2)
    buf = cli._app.current_buffer
    buf.text = "1"
    await poll
    assert buf.text == "1"
    buf.text = ""
    assert not _active(kb, Keys.F2)
    _dispatch(cli, SubmittedPrompt("1"))
    cli.chat.assert_called_once_with("1", images=None, voice_input=False)
    cli._turn_feedback.dismiss()


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["enter", "session", "typing"])
async def test_skip_does_not_submit_a_vote(terminal, monkeypatch, action):
    cli, kb, tasks = terminal
    hook = Mock(return_value=[{"token": "a" * 32, "number": 1}])
    monkeypatch.setattr(plugins, "invoke_hook", hook)
    _dispatch(cli)
    await (await asyncio.wait_for(tasks.get(), 2))
    assert _active(kb, Keys.F3)
    if action == "enter":
        _press(cli._app, Keys.ControlM)
    elif action == "session":
        cli.session_id = "other"
    else:
        cli._app.current_buffer.text = "2"
        cli._app.current_buffer.text = ""
    assert not _active(kb, Keys.F3)
    assert not cli._app.current_buffer.text and cli._pending_input.empty()
    await asyncio.sleep(0)
    assert tasks.empty() and all(call.kwargs["choice"] == "" for call in hook.call_args_list)


@pytest.mark.asyncio
async def test_invalid_or_ambiguous_offers_leave_the_composer_alone(terminal, monkeypatch):
    cli, kb, tasks = terminal
    offer = {"token": "a" * 32, "number": 1}
    hook = Mock(side_effect=[[], [offer, offer], [dict(offer, number=True)],
                             [dict(offer, token="invalid")], RuntimeError("offline")])
    monkeypatch.setattr(plugins, "invoke_hook", hook)
    for _ in range(5):
        _dispatch(cli)
        await (await asyncio.wait_for(tasks.get(), 2))
        assert not cli._turn_feedback.widget.filter()
        assert not _active(kb, Keys.F4)


@pytest.mark.asyncio
async def test_no_poll_on_automatic_failed_or_busy_turns(terminal):
    cli, kb, tasks = terminal
    _dispatch(cli, AutomaticPrompt("automatic"))
    _dispatch(cli, "unmarked")
    _dispatch(cli, outcome="error")
    cli._pending_input.put(SubmittedPrompt("next"))
    _dispatch(cli)
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert tasks.empty() and not _active(kb, Keys.F4)


def test_pipes_and_existing_shortcuts_are_untouched(monkeypatch):
    kb = KeyBindings()
    area = TextArea()
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    assert TurnFeedback.install(None, kb, area) is None
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    kb.add("f3")(lambda event: None)
    assert TurnFeedback.install(None, kb, area) is None
    assert len(kb.bindings) == 1
