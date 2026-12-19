"""A memo hit returns what a cold estimate of the same message would: values that compare equal but print
differently (0.0 / -0.0, 0 / 0.0 / False) never share an entry."""

import sys

import pytest
from hypothesis import example, given, strategies as st

import agent.model_metadata as mm

_SCALARS = st.one_of(st.booleans(), st.integers(-3, 3), st.floats(allow_nan=False, width=64), st.none())


def _row(value) -> dict:
    return {"role": "tool", "content": "x", "tool_call_id": "c1", "extra": value}


def _cold(row: dict) -> int:
    return (mm._estimate_message_tokens_without_images(row) + mm._count_image_tokens(row, 1)
            + mm.codex_reasoning_replay_tokens(row))


@given(first=_SCALARS, second=_SCALARS)
@example(first=0.0, second=-0.0)
@example(first=-0.0, second=0.0)
@example(first=0, second=False)
@example(first=0.0, second=0)
def test_a_warm_estimate_always_matches_a_cold_one(first, second):
    mm._MSG_TOKENS_CACHE.clear()
    mm.estimate_messages_tokens_rough([_row(first)])
    assert mm.estimate_messages_tokens_rough([_row(second)]) == _cold(_row(second))


@pytest.mark.skipif(sys.implementation.name != "cpython", reason="CPython object sizes")
def test_parallel_call_key_fits_its_accounted_structural_cost():
    from agent.model_metadata_token_memo import _LEAF_OVERHEAD_BYTES

    def owned_bytes(item):
        # Exclude shared tags and the pinned strings themselves, which are billed separately.
        if isinstance(item, tuple):
            return sys.getsizeof(item) + sum(map(owned_bytes, item))
        return sys.getsizeof(item) if type(item) is int else 0

    calls = [{"type": "function", "id": str(i), "function": {"name": "read_file", "arguments": "{}"}}
             for i in range(10)]
    row = {"role": "assistant", "content": "", "tool_calls": calls}
    pins = mm.MemoPins()
    key = mm._msg_fingerprint(row, pins)
    assert owned_bytes(key) + sys.getsizeof(pins) <= len(pins) * _LEAF_OVERHEAD_BYTES


def test_nested_edits_preserve_container_boundaries_and_scalar_types():
    text = "tool result"
    row = _row(None)
    mm._MSG_TOKENS_CACHE.clear()
    for value in ([[text], text], [[text, text]], [(text,), text], [text, id(text)], [text, text],
                  {"a": [True, 1]}, {"a": [1, True]}, {"a": [-0.0, 0.0]}):
        row["extra"] = value
        assert mm.estimate_messages_tokens_rough([row]) == _cold(row)


@pytest.mark.parametrize("depth", [1, 600])
def test_provider_carrier_changes_reprice_warm_messages(monkeypatch, depth):
    argument = "x"
    for _ in range(depth):
        argument = [argument]
    row = {"role": "assistant", "content": "", "fixture_carrier": "a" * 4000,
           "tool_calls": [{"function": {"name": "lookup", "arguments": argument}}]}
    original = mm.unpriced_replay_fields()
    counts = []
    for fields in (original, original | {"fixture_carrier"}, original):
        monkeypatch.setattr(mm, "unpriced_replay_fields", lambda current=fields: current)
        counts.append(mm.estimate_messages_tokens_rough([row]))
        assert counts[-1] == _cold(row)
    assert counts[0] == counts[2] > counts[1]
