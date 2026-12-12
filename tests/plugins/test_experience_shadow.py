"""Read-only shadow measurement using the observer and actual file tool envelopes."""

import argparse
import json

import pytest

from hermes_constants import get_hermes_home
from plugins.experience_ledger import Observer
from plugins.experience_ledger.ledger import database, rate, run_command, setup_parser
from tools.builtin.files.tool import read_file_tool


@pytest.fixture
def shadow(capsys):
    parser = argparse.ArgumentParser()
    setup_parser(parser)

    def report(*args):
        run_command(parser.parse_args(["shadow", *args]))
        return json.loads(capsys.readouterr().out)

    return report


def read(observer, result, path="private-path", status="ok", same_batch=False, **kwargs):
    if not same_batch:
        observer.api(turn_id="t")
    assert observer.tool(turn_id="t", tool_name="read_file", args={"path": path, **kwargs},
                         result=result, status=status) is None


def test_native_stub_and_external_change_are_not_savings(tmp_path, monkeypatch, shadow):
    monkeypatch.setenv("TERMINAL_ENV", "local")
    monkeypatch.setenv("TERMINAL_CWD", str(tmp_path))
    target = tmp_path / "sample.txt"
    target.write_text("original\n")
    observer = Observer()
    observer.begin(turn_id="t")
    for _ in range(2):
        read(observer, read_file_tool(str(target), task_id="shadow-native"), str(target))
    target.write_text("changed by another process\n")
    read(observer, read_file_tool(str(target), task_id="shadow-native"), str(target))
    observer.end(turn_id="t", completed=True)
    report = shadow()
    assert report["already_deduplicated"] == 1
    assert report["different_results"] == 1
    assert report["identical_results"] == 0
    assert report["observed_repeat_turns"] == report["best_case_repeat_turns"] == 1
    assert report["latest_risk_ids"] == [1]


def test_shadow_bounds_privacy_review_and_expiry(shadow):
    observer = Observer()
    home = get_hermes_home()
    for interrupted in (False, True):
        observer.begin(turn_id="t")
        for _ in range(3):
            read(observer, '{"content":"private-output"}')
        observer.end(turn_id="t", completed=True, interrupted=interrupted)
    report = shadow()
    assert report["identical_results"] == 2
    assert report["observed_repeat_turns"] == report["eligible_turns"] == 1
    assert report["best_case_repeat_turns"] == 0
    assert report["latest_match_ids"] == [1]
    rate(home, 1, "verified")
    assert shadow()["operator_verified_matching_turns"] == 1
    assert b"private-" not in (home / "experience-ledger" / "turns.sqlite3").read_bytes()
    with database(home) as conn:
        conn.execute("UPDATE turns SET recorded = 0")
    assert shadow()["eligible_turns"] == 0
    with database(home) as conn:
        assert not conn.execute("SELECT 1 FROM read_shadow").fetchone()


def test_batch_boundaries_mutations_and_unsupported_results(shadow):
    observer = Observer()
    observer.begin(turn_id="t")
    payload = '{"content":"sample"}'
    read(observer, payload)
    read(observer, payload, same_batch=True)
    read(observer, payload, offset=2)
    observer.tool(turn_id="t", tool_name="terminal", status="error")
    read(observer, payload)
    read(observer, "broken")
    read(observer, payload)
    read(observer, "x" * 131073)
    read(observer, payload)
    read(observer, None, status="error")
    read(observer, payload)
    observer.end(turn_id="t", completed=True)
    report = shadow()
    assert report["unverified_results"] == 3
    assert report["identical_results"] == report["different_results"] == 0
    assert report["latest_risk_ids"] == [1]


def test_proposal_report_excludes_discovery_and_overlapping_turns(shadow, capsys):
    observer = Observer()
    for session in ("first", "first", "second"):
        observer.begin(turn_id="t", session_id=session)
        for _ in range(3):
            read(observer, '{"content":"example"}')
        observer.end(turn_id="t", completed=True)
    parser = argparse.ArgumentParser()
    setup_parser(parser)
    run_command(parser.parse_args(["hypotheses"]))
    key, = json.loads(capsys.readouterr().out)["created"]
    assert shadow("--id", key)["shadow"]["eligible_turns"] == 0
    with database(get_hermes_home()) as conn:
        conn.execute("UPDATE turns SET recorded = (SELECT proposed FROM hypotheses) + 5 WHERE id > 1")
        conn.execute("UPDATE turns SET elapsed_ms = 6000 WHERE id = 2")
    report = shadow("--id", key)
    assert report["synthetic_replay"] is None
    assert report["shadow"]["latest_match_ids"] == [3]
    assert shadow()["eligible_turns"] == 3
    with pytest.raises(SystemExit, match="repeated_reads"):
        shadow("--id", "unknown")
