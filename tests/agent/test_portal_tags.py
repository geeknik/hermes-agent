"""Verify Portal cache routing without product or session attribution tags."""

from __future__ import annotations


def test_nous_profile_omits_attribution_without_session():
    from providers import get_provider_profile

    assert "tags" not in get_provider_profile("nous").build_extra_body()


def test_ambient_context_set_none_clears():
    """set_conversation_context(None) clears the routing context (and coerces '')."""
    from agent.portal_tags import (
        get_conversation_context,
        reset_conversation_context,
        set_conversation_context,
    )

    for empty in (None, ""):
        token = set_conversation_context(empty)
        try:
            assert get_conversation_context() is None
        finally:
            reset_conversation_context(token)


def test_ambient_context_propagates_via_thread_context_helper():
    """propagate_context_to_thread carries the context onto executor workers (MoA path)."""
    from concurrent.futures import ThreadPoolExecutor

    from agent.portal_tags import (
        get_conversation_context,
        reset_conversation_context,
        set_conversation_context,
    )
    from tools.context import propagate_context_to_thread

    token = set_conversation_context("moa-root")
    try:
        with ThreadPoolExecutor(max_workers=1) as ex:
            plain = ex.submit(get_conversation_context).result()
            propagated = ex.submit(
                propagate_context_to_thread(get_conversation_context)
            ).result()
    finally:
        reset_conversation_context(token)

    # Bare submit loses the ContextVar; the propagation wrapper keeps it.
    assert plain is None
    assert propagated == "moa-root"


def test_nous_sticky_key_uses_root_without_attribution():
    """A rotated segment and its auxiliary calls should share cache affinity."""
    from agent.portal_tags import (
        reset_conversation_context,
        set_conversation_context,
    )
    from providers import get_provider_profile

    profile = get_provider_profile("nous")
    token = set_conversation_context("root-conversation")
    try:
        # Rotated segment id passed explicitly — root still wins.
        body = profile.build_extra_body(session_id="segment-after-compaction")
        assert body["session_id"] == "root-conversation"
        assert "tags" not in body

        # Auxiliary call sites pass no session_id but inherit the context.
        aux = profile.build_extra_body()
        assert aux["session_id"] == "root-conversation"
        assert "tags" not in aux
    finally:
        reset_conversation_context(token)


def test_compress_context_preserves_ambient_context(monkeypatch):
    """In-turn compaction inherits the turn's root and restores it untouched."""
    import agent.compaction.conversation_compression as cc
    from agent.portal_tags import (
        get_conversation_context,
        reset_conversation_context,
        set_conversation_context,
    )
    from run_agent import AIAgent

    seen = {}

    def _fake_compress(agent, messages, system_message, **kwargs):
        seen["conversation"] = get_conversation_context()
        return ([], "")

    monkeypatch.setattr(cc, "compress_context", _fake_compress)

    class _Agent:
        def _conversation_root_id(self):
            # A rotated segment id must never win over the ambient root.
            return "segment-after-compaction"

    token = set_conversation_context("outer-root")
    try:
        AIAgent._compress_context(_Agent(), [], "sys")
        assert seen["conversation"] == "outer-root"
        assert get_conversation_context() == "outer-root"
    finally:
        reset_conversation_context(token)
