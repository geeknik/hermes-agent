"""Profile isolation, measurement semantics and retention for the coding observer."""

from concurrent.futures import ThreadPoolExecutor

import pytest

from hermes_constants import get_hermes_home
from plugins.experience_ledger import Observer
from plugins.experience_ledger.ledger import database, observations, rate, status


def test_coding_turn_does_not_self_verify_or_store_content():
    home = get_hermes_home()
    observer = Observer()
    observer.begin(turn_id="private-turn", session_id="private-session", user_message="private-input")
    observer.api(turn_id="private-turn", usage={"total_tokens": 122})
    observer.api(turn_id="private-turn", usage=None)
    for limit in (2000, 200, 200):
        observer.tool(turn_id="private-turn", tool_name="read_file", status="ok",
                      args={"path": "private-path", "limit": limit}, result="private-output")
    for command, code in (("pytest tests", 1), ("pytest tests", 0), ("pytest | cat", 0)):
        observer.tool(turn_id="private-turn", tool_name="terminal", args={"command": command},
                      status="error" if code else "ok", result=f'{{"exit_code": {code}}}')
    observer.end(turn_id="private-turn", completed=True)
    observer.end(turn_id="private-turn", completed=True)
    report = status(home)
    assert report["turn_states"] == {"completed": 1}
    assert report["operator_outcomes"] == {"unrated": 1}
    assert (report["responses"], report["metered_responses"], report["reported_tokens"]) == (2, 1, 122)
    assert (report["reads"], report["repeated_reads"], report["tool_errors"]) == (3, 1, 1)
    assert report["test_runs_zero_exit"] == report["test_runs_nonzero_exit"] == 1
    data = (home / "experience-ledger" / "turns.sqlite3").read_bytes()
    assert b"private-" not in data and b"pytest tests" not in data
    number = observations(home)[0]["id"]
    rate(home, number, "needs_correction")
    assert status(home)["operator_outcomes"] == {"needs_correction": 1}
    with database(home) as conn:
        conn.execute("UPDATE turns SET recorded = 0")
    assert observations(home) == []
    with pytest.raises(ValueError):
        rate(home, number, "verified")


def test_parallel_tools_and_overlapping_profile_turns(tmp_path, monkeypatch):
    observer = Observer()
    first = get_hermes_home()
    observer.begin(turn_id="same")
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = [pool.submit(observer.tool, turn_id="same", tool_name="patch", status="ok") for _ in range(16)]
        for job in jobs:
            job.result()
    other = tmp_path / "other"
    other.mkdir()
    with monkeypatch.context() as patch:
        patch.setenv("HERMES_HOME", str(other))
        observer.begin(turn_id="same")
        observer.tool(turn_id="same", tool_name="terminal", status="error")
        observer.end(turn_id="same", completed=False, interrupted=True)
        assert status(other)["turn_states"] == {"interrupted": 1}
    observer.end(turn_id="same", completed=True)
    assert status(first)["edits"] == 16
    assert status(other)["edits"] == 0


def test_ignores_chat_and_child_turns_and_fails_open_on_link(tmp_path):
    home = get_hermes_home()
    observer = Observer()
    observer.begin(turn_id="chat")
    observer.end(turn_id="chat", completed=True)
    observer.begin(turn_id="child", parent_session_id="parent")
    observer.tool(turn_id="child", tool_name="read_file", status="ok")
    observer.end(turn_id="child", completed=True)
    folder = home / "experience-ledger"
    assert not folder.exists()
    folder.symlink_to(tmp_path, target_is_directory=True)
    observer.begin(turn_id="turn")
    observer.tool(turn_id="turn", tool_name="terminal", status="ok")
    observer.end(turn_id="turn", completed=True)
    assert not (tmp_path / "turns.sqlite3").exists()
