"""Optional local ratings. No feedback key or plugin response enters chat history."""

from __future__ import annotations

import asyncio
import logging
import re
import sys
from functools import partial

from prompt_toolkit.filters import Condition
from prompt_toolkit.layout import ConditionalContainer, Window
from prompt_toolkit.layout.controls import FormattedTextControl

from hermes_cli.cli_subagent_monitor import modal_prompt_active
from hermes_constants import get_hermes_home

_KEYS = ("f2", "f3", "f4")
_LOG = logging.getLogger(__name__)


def _invoke(session_id: str, started_at: float, choice: str, token: str) -> dict:
    from hermes_cli.plugins import invoke_hook

    try:
        results = invoke_hook("on_cli_feedback", session_id=session_id, started_at=started_at,
                              choice=choice, token=token)
    except (ImportError, OSError, RuntimeError, TypeError, ValueError) as exc:
        _LOG.debug("Terminal feedback unavailable (%s)", type(exc).__name__)
        return {}
    return results[0] if len(results) == 1 and type(results[0]) is dict else {}


class TurnFeedback:
    """A transient footer owned by the interactive terminal, never a blocking prompt."""

    @classmethod
    def install(cls, cli, kb, input_area) -> TurnFeedback | None:
        if not all(getattr(stream, "isatty", lambda: False)() for stream in (sys.stdin, sys.stdout)):
            return None
        # Preserve custom bindings, including a remapped push-to-talk key.
        if any(binding.keys[0] in _KEYS for binding in kb.bindings):
            return None
        return cls(cli, kb, input_area.buffer)

    def __init__(self, cli, kb, buffer):
        self.cli = cli
        self.buffer = buffer
        self.home = get_hermes_home()
        self._pending = None
        self._token = ""
        self._text = ""
        self.widget = ConditionalContainer(
            Window(FormattedTextControl(lambda: self._text), wrap_lines=True),
            filter=Condition(lambda: bool(self._text) and self._idle()),
        )
        buffer.on_text_changed += self._edited
        active = Condition(lambda: bool(self._token) and self._idle())
        for index, key in enumerate(_KEYS, 1):
            kb.add(key, filter=active)(partial(self._answer, str(index)))

    def _idle(self) -> bool:
        cli = self.cli
        return bool(
            self._pending and self._pending[0] == cli.session_id
            and not (cli._agent_running or cli._should_exit or self.buffer.text or cli._attached_images)
            and not getattr(cli, "_voice_mode", False) and not modal_prompt_active(cli)
            and not cli._prompt_stash.panel_open and not getattr(cli, "_pending_resume_sessions", None)
            and cli._pending_input.empty() and cli._app.current_buffer is self.buffer
        )

    def _edited(self, buffer):
        if buffer.text:
            self.dismiss()

    def dismiss(self):
        self._pending = None
        self._token = self._text = ""

    def request(self, session_id: str, started_at: float):
        """Called by the REPL worker. Discard late results after any new input."""
        loop = self.cli._app.loop
        if loop is None or self.home != get_hermes_home():
            return
        self._pending = turn = (session_id, started_at)
        if not self._idle():
            self.dismiss()
            return
        try:
            loop.call_soon_threadsafe(self._start, turn, "", "")
        except RuntimeError:
            # The prompt application can exit between completion and scheduling.
            self.dismiss()

    def _answer(self, choice, event):
        if self._token and self._idle():
            token, self._token = self._token, ""
            self._text = ""
            self._start(self._pending, choice, token)

    def _start(self, turn, choice, token):
        if turn is self._pending and self.home == get_hermes_home() and self._idle():
            self.cli._app.create_background_task(self._update(turn, choice, token))

    async def _update(self, turn, choice, token):
        result = await asyncio.to_thread(_invoke, *turn, choice, token)
        if turn is not self._pending or not self._idle() or self.home != get_hermes_home():
            return
        if choice:
            self._text = "Rating saved locally." if result.get("accepted") is True else "Rating not confirmed."
        else:
            number, key = result.get("number"), result.get("token")
            if type(number) is not int or not 0 < number < 2**63:
                return
            if type(key) is not str or not re.fullmatch("[0-9a-f]{32}", key):
                return
            self._token = key
            self._text = (f"Rate turn #{number} locally   F2 Verified   F3 Needed correction   "
                          "F4 Rejected   Enter Skip")
        asyncio.get_running_loop().call_later(3 if choice else 300, self._expire, turn)
        self.cli._app.invalidate()

    def _expire(self, turn):
        if self._pending is turn:
            self.dismiss()
            self.cli._app.invalidate()
