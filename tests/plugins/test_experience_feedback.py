"""Terminal-only feedback for measured turns, across independent plugin registrations."""

import re
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from hermes_constants import get_hermes_home
from plugins.experience_ledger import ledger, register, rollout


def _hooks(enabled=True):
    hooks = {}
    ctx = SimpleNamespace(register_hook=hooks.__setitem__, register_cli_command=lambda **kwargs: None,
                          get_config=lambda key, default: {"post_turn_feedback": enabled}.get(key, default))
    register(ctx)
    return hooks


def _complete(hooks, session="private-session", *, tool="patch", measured=True, platform="cli", **end):
    submission = dict(session_id=session, started_at=time.time())
    hooks["pre_llm_call"](turn_id="private-turn", session_id=session, platform=platform)
    hooks["post_tool_call"](turn_id="private-turn", tool_name=tool, status="ok",
                            args={"command": "pytest -q"}, result={"exit_code": 0})
    if measured:
        hooks["post_api_request"](turn_id="private-turn", usage={"total_tokens": 500}, api_duration=1)
    hooks["on_session_end"](turn_id="private-turn", **({"completed": True} | end))
    return submission


def test_gateway_observation_matches_only_the_submitting_terminal_across_processes(tmp_path, monkeypatch, capsys):
    home = get_hermes_home()
    started = time.time()
    subprocess.run([sys.executable, "-B", "-c", """
from tests.plugins.test_experience_feedback import _complete, _hooks
_complete(_hooks(), tool='terminal')
"""], check=True, timeout=60)
    review = _hooks()["on_cli_feedback"]
    submission = dict(session_id="private-session", started_at=started)
    with monkeypatch.context() as patch:
        patch.setenv("HERMES_HOME", str(tmp_path / "other"))
        assert review(**submission) is None
    assert review(session_id="different", started_at=started) is None
    assert review(session_id="private-session", started_at=started + 600) is None
    offer = review(**submission)
    assert offer["number"] == 1 and re.fullmatch("[0-9a-f]{32}", offer["token"])
    assert review(**submission) is None
    data = (home / "experience-ledger" / "turns.sqlite3").read_bytes()
    assert all(word not in data for word in (b"private-", b"pytest", offer["token"].encode()))
    vote = dict(**submission, token=offer["token"], choice="1")
    for invalid in ({"choice": "yes"}, {"session_id": "another"}, {"started_at": started - 1},
                    {"token": "broken"}, {"token": "0" * 32}):
        assert review(**(vote | invalid)) == {"accepted": False}
    assert review(**vote) == {"accepted": True}
    assert review(**vote) == {"accepted": False}
    assert ledger.status(home)["operator_outcomes"] == {"verified": 1}
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("options", [
    {"completed": False}, {"failed": True}, {"interrupted": True}, {"measured": False},
    {"tool": "read_file"}, {"platform": "telegram"}, {"session": ""},
])
def test_sampling_requires_completed_measured_local_edits_or_checks(options):
    assert _hooks()["on_cli_feedback"](**_complete(_hooks(), **options)) is None


def test_one_offer_per_group_and_rate_limits_even_if_ignored(monkeypatch):
    start = time.time()
    observer = _hooks()
    review = _hooks()["on_cli_feedback"]

    def ask(seconds, session):
        monkeypatch.setattr(time, "time", lambda: start + seconds)
        return review(**_complete(observer, session))

    assert ask(0, "a")
    assert ask(3599, "b") is None
    assert ask(3600, "a") is None
    assert ask(3600, "b")
    assert ask(7200, "c")
    assert ask(86399, "d") is None
    assert ask(86400, "d")
    assert ledger.status(get_hermes_home())["operator_outcomes"] == {"unrated": 7}


@pytest.mark.parametrize("invalidate", ["timeout", "manual", "newer"])
def test_vote_cannot_override_another_review_or_rate_an_obsolete_turn(invalidate, monkeypatch):
    home = get_hermes_home()
    observer = _hooks()
    submission = _complete(observer)
    review = _hooks()["on_cli_feedback"]
    offer = review(**submission)
    if invalidate == "manual":
        ledger.rate(home, offer["number"], "rejected")
    elif invalidate == "newer":
        _complete(observer, measured=False)
    else:
        later = time.time() + 301
        monkeypatch.setattr(time, "time", lambda: later)
    assert review(**submission, token=offer["token"], choice="1") == {"accepted": False}
    with ledger.database(home) as conn:
        assert not conn.execute("SELECT count(*) FROM feedback_links").fetchone()[0]
        assert conn.execute("SELECT verdict FROM turns WHERE id=1").fetchone()[0] == (
            "rejected" if invalidate == "manual" else "unrated"
        )


def test_concurrent_offers_and_votes_are_single_use():
    submission = _complete(_hooks())
    review = _hooks()["on_cli_feedback"]
    with ThreadPoolExecutor(max_workers=4) as pool:
        offers = list(pool.map(lambda _: review(**submission), range(4)))
        offer, = [o for o in offers if o]
        votes = list(pool.map(lambda c: review(**submission, token=offer["token"], choice=c), "123"))
    assert sum(v["accepted"] for v in votes) == 1


@pytest.mark.parametrize(("choice", "verdict"), [("2", "needs_correction"), ("3", "rejected")])
def test_review_consumes_offer_and_stops_exposed_rollout_atomically(choice, verdict, monkeypatch):
    home = get_hermes_home()
    submission = _complete(_hooks())
    review = _hooks()["on_cli_feedback"]
    offer = review(**submission)
    with ledger.database(home) as conn:
        rollout._ensure(conn)
        conn.execute("INSERT INTO rollouts(id,started) VALUES ('example', ?)", (int(time.time()),))
        conn.execute("INSERT INTO exposures VALUES (?, 'example')", (offer["number"],))

    def fail(*args):
        raise sqlite3.OperationalError("unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(rollout, "review", fail)
        assert not review(**submission, token=offer["token"], choice=choice)["accepted"]
    assert ledger.status(home)["operator_outcomes"] == {"unrated": 1}
    assert review(**submission, token=offer["token"], choice=choice)["accepted"]
    with ledger.database(home) as conn:
        assert conn.execute("SELECT reason FROM rollouts").fetchone()[0] == verdict
        assert conn.execute("SELECT verdict FROM turns").fetchone()[0] == verdict


def test_disabled_collection_and_unavailable_storage_never_create_a_prompt():
    home = get_hermes_home()
    review = _hooks()["on_cli_feedback"]
    assert review(session_id="none", started_at=time.time()) is None
    assert not (home / "experience-ledger").exists()
    assert review(**_complete(_hooks(False))) is None
    assert _hooks(False)["on_cli_feedback"](**_complete(_hooks())) is None
    (home / "experience-ledger" / "turns.sqlite3").write_bytes(b"bad database")
    assert review(session_id="private-session", started_at=time.time()) is None
