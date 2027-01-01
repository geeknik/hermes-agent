"""Profile isolation, measurement semantics and retention for the coding observer."""

import argparse
import json
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from hermes_constants import get_hermes_home
from plugins.experience_ledger import Observer, Turn, ledger, register
from plugins.experience_ledger.ledger import database, observations, patterns, rate, record, status
from terminal_backends.local import LocalEnvironment
from tools.terminal_tool_result import finalize_foreground_result


def test_weekly_windows_and_skill_scope(monkeypatch, capsys, tmp_path):
    hooks, cli = {}, {}
    register(SimpleNamespace(register_hook=hooks.__setitem__, register_cli_command=cli.update))
    parser = argparse.ArgumentParser()
    cli["setup_fn"](parser)
    home = get_hermes_home()
    now = int(time.time())
    week = 7 * 86400
    clock = SimpleNamespace(time=lambda: stamp)
    monkeypatch.setattr(ledger, "time", clock)
    for stamp in (now - 2 * week, now - week, now, now + 1):
        record(home, Turn("group", calls=4, errors=1, reads=2, repeats=1, test_passes=1), "completed", 1)
        hooks["on_skill_lifecycle"](action="loaded", skill_name="private-skill")
    stamp = now
    for action in ("patched", "edited", "viewed"):
        hooks["on_skill_lifecycle"](action=action, skill_name="private-skill")
    hooks["on_skill_lifecycle"](action="loaded", skill_name="other")
    rate(home, 3, "verified")

    def report(*args):
        cli["handler_fn"](parser.parse_args(["weekly", *args]))
        return json.loads(capsys.readouterr().out)

    assert report()["current"]["skills"]["patches_per_use"] == 1
    data = report("--skill", "private-skill")
    current, previous = data["current"], data["previous"]
    assert current["turns"] == previous["turns"] == 1
    assert current["tool_error_rate"] == 0.25
    assert current["repeated_read_rate"] == 0.5
    assert current["test_runs_zero_exit"] == 1
    assert current["verified_rate"] == 1
    assert previous["verified_rate"] is None
    assert current["skills"]["patches_per_use"] == 2
    assert previous["skills"]["patches_per_use"] == 0
    assert report("--skill", "missing")["current"]["skills"] is None
    assert b"private-skill" not in (home / "experience-ledger" / "turns.sqlite3").read_bytes()
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    empty = report()["current"]
    assert empty["skills"] is None and empty["turns"] == 0
    assert empty["tool_error_rate"] is None and empty["repeated_read_rate"] is None


def test_turn_eviction_cost_is_independent_of_unrelated_skill_loads():
    home = get_hermes_home()
    for _ in range(34):
        record(home, Turn("group", loaded_skills={"example"}), "completed", 1)

    with database(home) as conn:
        def evict(number):
            steps = 0

            def count_steps():
                nonlocal steps
                steps += 100
                return 0

            conn.set_progress_handler(count_steps, 100)
            try:
                conn.execute("DELETE FROM turns WHERE id = ?", (number,))
            finally:
                conn.set_progress_handler(None, 0)
            return steps

        sparse = evict(1)
        conn.executemany("INSERT INTO skill_turns SELECT id, ? FROM turns WHERE id > 2",
                         [(bytes([n]) * 16,) for n in range(31)])
        dense = evict(2)
        assert conn.execute("SELECT count(*) FROM skill_turns").fetchone()[0] == 32 * 32
        # Allow planner and VM variation, but not a scan of all 992 extra links.
        assert dense <= sparse + 1000


def test_skill_links_age_out_before_turns_and_keep_recent_selections(monkeypatch):
    home = get_hermes_home()
    now = int(time.time())
    monkeypatch.setattr(ledger, "time", SimpleNamespace(time=lambda: now))
    for _ in range(3):
        record(home, Turn("group", is_first_turn=True, loaded_skills={"example"}), "completed", 1)
    with database(home) as conn:
        conn.execute("UPDATE turns SET recorded = ? WHERE id = 1", (now - 31 * 86400,))
        conn.execute("UPDATE turns SET recorded = ? WHERE id = 2", (now - 14 * 86400,))
    with database(home) as conn:
        assert [r[0] for r in conn.execute("SELECT turn_id FROM skill_selection ORDER BY turn_id")] == [2, 3]
        assert [r[0] for r in conn.execute("SELECT turn_id FROM skill_turns")] == [3]
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()


def test_patch_without_load_has_no_rate_and_expires(monkeypatch):
    home = get_hermes_home()
    now = int(time.time())
    monkeypatch.setattr(ledger, "time", SimpleNamespace(time=lambda: now))
    ledger.observe_skill(action="loaded", skill_name="")
    ledger.observe_skill(action="loaded", skill_name="x" * 513)
    ledger.observe_skill(action="patched", skill_name="example")
    activity = ledger._weekly(home, SimpleNamespace(skill=None))["current"]["skills"]
    assert (activity["uses"], activity["patches"], activity["patches_per_use"]) == (0, 1, None)
    now += 14 * 86400
    with database(home) as conn:
        assert conn.execute("SELECT count(*) FROM skill_events").fetchone()[0] == 0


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


@pytest.mark.parametrize(("options", "result"), [
    ({"background": True}, {"exit_code": 0}),
    ({"timeout": 86400}, '{"session_id": "job", "pid": 42, "exit_code": 0}'),
])
def test_background_launch_is_not_a_test_outcome(options, result):
    observer = Observer()
    observer.begin(turn_id="launch")
    observer.tool(turn_id="launch", tool_name="terminal", status="ok",
                  args={"command": "pytest tests", **options}, result=result)
    observer.end(turn_id="launch", completed=True)
    report = status(get_hermes_home())
    assert report["turn_states"] == {"completed": 1}
    assert report["test_runs_zero_exit"] == report["test_runs_nonzero_exit"] == 0


def test_final_verification_exit_has_a_kind_without_inflating_test_counts():
    home = get_hermes_home()
    for command, code, kind in (
        ("cd ./repo && lake build Main 2>&1", 0, "build"),
        ("lake env lean Private.lean", 1, "typecheck"),
        ("ruff check src", 0, "lint"),
        ("tsc --noEmit", 2, "typecheck"),
        ("cargo build", 0, "build"),
        ("python3 -m py_compile private.py", 0, "compile"),
    ):
        turn = Turn("group")
        turn.tool("terminal", {"command": command}, "error" if code else "ok", {"exit_code": code}, 1)
        record(home, turn, "completed", 1)
        row = observations(home)[0]
        assert row["check_grade"] == ("nonzero_exit" if code else "zero_exit")
        assert row["check_kind"] == kind and row["verdict"] == "unrated"
        assert row["test_passes"] == row["test_failures"] == 0
    current = ledger._weekly(home, SimpleNamespace(skill=None))["current"]
    assert current["check_kinds"] == {"build": 2, "typecheck": 2, "lint": 1, "compile": 1}
    assert current["check_coverage"]["graded_reviewed"] == 0


def test_unattributable_and_conflicting_verification_exits_stay_ungraded():
    for command, code in (("cd missing && lake build", 1), ("lake build | tail", 0),
                          ("ruff check --fix", 0), ("tsc --noEmit --help", 0),
                          ("cargo build; echo done", 0), ("mypy src", 124)):
        turn = Turn("group")
        turn.tool("terminal", {"command": command}, "ok", {"exit_code": code}, 1)
        assert turn.check_result()[0] is None
    turn = Turn("group")
    turn.tool("terminal", {"command": "pytest"}, "ok", {"exit_code": 0}, 1)
    turn.tool("terminal", {"command": "ruff check ."}, "error", {"exit_code": 1}, 1)
    assert turn.check_result() == (None, "mixed_exits")


def test_weekly_check_agreement_requires_both_signals_on_the_same_completed_turn(monkeypatch):
    home = get_hermes_home()
    now = int(time.time())
    boundary = now - 7 * 86400
    monkeypatch.setattr(ledger, "time", SimpleNamespace(time=lambda: stamp))
    for stamp, group, command, code, verdict, state in (
        (boundary, "old", "pytest", 0, "unrated", "completed"),
        (now, "first", "pytest", 0, "verified", "completed"),
        (now, "first", "pytest", 0, "needs_correction", "completed"),
        (now, "first", "pytest", 1, "rejected", "completed"),
        (now, "second", "ruff check", 1, "verified", "completed"),
        (now, "second", "pytest", 1, "needs_correction", "completed"),
        (now, "private", "pytest | tail", 0, "verified", "completed"),
        (now, "private", "pytest", 0, "verified", "interrupted"),
        (now, "private", "pytest", 0, "unrated", "completed"),
        (now, "private", "pytest", 0, "unrated", "completed"),
        (now, "private", "echo done", 0, "unrated", "completed"),
    ):
        turn = Turn(group)
        turn.tool("terminal", {"command": command}, "error" if code else "ok", {"exit_code": code}, 1)
        record(home, turn, state, 1)
        if verdict != "unrated":
            rate(home, observations(home)[0]["id"], verdict)

    report = ledger._weekly(home, SimpleNamespace(skill=None))
    assert report["previous"]["check_agreement"]["rate"] is None
    current = report["current"]["check_agreement"]
    assert current["compared"] == 5 and current["session_groups"] == 2
    assert current["agreements"] == 3 and current["disagreements"] == 2 and current["rate"] == 0.6
    assert current["reviewed_ungraded"] == 1 and current["graded_unreviewed"] == 2
    assert current["neither"] == 1 and current["review_ids"] == [10]
    assert current["by_kind"]["test"]["zero_exit"]["needs_correction"] == 1
    assert current["by_kind"]["lint"]["nonzero_exit"]["verified"] == 1
    assert "private" not in json.dumps(current)
    rate(home, 3, "verified")
    rate(home, 5, "unrated")
    revised = ledger._weekly(home, SimpleNamespace(skill=None))["current"]["check_agreement"]
    assert revised["compared"] == 4 and revised["rate"] == 1
    assert revised["review_ids"] == [10, 5]


@pytest.mark.parametrize(("command", "code", "grade"), [
    ("cd project && PYTHONPATH= .venv/bin/python -m pytest -q tests", 0, "zero_exit"),
    ("venv/bin/pytest -v", 1, "nonzero_exit"),
    ("cd project && cargo test", 0, "zero_exit"),
    ("cd missing && pytest", 1, None),
    ("cd project && pytest --collect-only", 0, None),
    ("cd project && pytest | tail", 0, None),
    ("cd project && pytest; true", 0, None),
    ("cd $(something) && pytest", 0, None),
    ("PYTHONPATH= .venv/bin/python -m pytest --help", 0, None),
])
def test_project_test_commands_require_attributable_exits(command, code, grade):
    turn = Turn("group")
    turn.tool("terminal", {"command": command}, "error" if code else "ok", {"exit_code": code}, 1)
    assert turn.check_result()[0] == grade
    if grade:
        assert turn.check_kind == "test"
        turn.tool("patch", {}, "ok", {}, 1)
        assert turn.check_result() == (None, "later_tool")


def test_check_grades_are_separate_from_operator_review():
    home = get_hermes_home()
    for code in (0, 1):
        turn = Turn("group")
        turn.tool("patch", {}, "ok", {}, 1)
        turn.tool("terminal", {"command": "python -m pytest tests -q"},
                  "error" if code else "ok", {"exit_code": code}, 1)
        record(home, turn, "completed", 10)
    failed, passed = observations(home)
    assert [failed["check_grade"], passed["check_grade"]] == ["nonzero_exit", "zero_exit"]
    assert failed["verdict"] == passed["verdict"] == "unrated"
    rate(home, passed["id"], "rejected")
    current = ledger._weekly(home, SimpleNamespace(skill=None))["current"]
    assert current["check_grades"] == {"zero_exit": 1, "nonzero_exit": 1, "ungraded": 0}
    assert current["reviewed"] == 1 and current["verified"] == 0
    assert observations(home, passed["id"])[0]["verdict"] == "rejected"
    with database(home) as conn:
        conn.execute("DELETE FROM turns")
        assert conn.execute("SELECT count(*) FROM check_grades").fetchone()[0] == 0


@pytest.mark.parametrize("case", [
    "legacy", "mixed", "patch", "execute_code", "background", "interrupted",
    "pytest --collect-only", "pytest --version", "pytest | cat", "pytest || true",
])
def test_ambiguous_checks_stay_ungraded(case):
    home = get_hermes_home()
    turn = Turn("group")
    if case == "legacy":
        turn.test_passes = 1
    else:
        if case == "mixed":
            turn.tool("terminal", {"command": "pytest"}, "error", {"exit_code": 1}, 1)
        command = case if case.startswith("pytest") else "pytest"
        turn.tool("terminal", {"command": command}, "ok", {"exit_code": 0}, 1)
        if case in ("patch", "execute_code"):
            turn.tool(case, {}, "ok", {}, 1)
        if case == "background":
            turn.tool("terminal", {"command": "pytest", "background": True}, "ok", {}, 1)
    record(home, turn, "interrupted" if case == "interrupted" else "completed", 1)
    assert observations(home)[0]["check_grade"] == "ungraded"


def test_wrapper_status_is_a_hint_only_and_expires_with_the_turn():
    home = get_hermes_home()
    observer = Observer()
    for codes in ((0,), (1,), (0, 1)):
        observer.begin(turn_id="wrapper")
        for code in codes:
            command = 'cd ./private && lake env lean Main.lean 2>&1 | head -30; echo "EXIT=${PIPESTATUS[0]}"'
            observer.tool(turn_id="wrapper", tool_name="terminal", status="ok", args={"command": command},
                          result=json.dumps({"exit_code": 0, "output": f"private-note\nEXIT={code}\n"}))
        observer.end(turn_id="wrapper", completed=True)
    rows = observations(home)
    assert [r["wrapper_status"] for r in rows] == ["mixed", "nonzero_seen", "zero_seen"]
    assert all(r["check_grade"] == "ungraded" and r["verdict"] == "unrated" for r in rows)
    assert ledger._weekly(home, SimpleNamespace(skill=None))["current"]["wrapper_status"] == {
        "completed": 3, "zero_seen": 1, "nonzero_seen": 1, "mixed": 1, "additional_ungraded": 3,
    }
    assert b"private-note" not in (home / "experience-ledger" / "turns.sqlite3").read_bytes()
    with database(home) as conn:
        conn.execute("DELETE FROM turns")
        assert not conn.execute("SELECT 1 FROM wrapper_status").fetchone()


def test_wrapper_status_requires_an_unambiguous_marker_and_finished_foreground_shell():
    cmd = 'pytest | tail -n 2; echo RC=${PIPESTATUS[0]}'
    for command, output in ((cmd, "RC=0\nmore"), (cmd, "RC=1\nRC=0"), (cmd, "RC=124"),
                            (cmd, "EXIT=0"), (cmd.replace("[0]", "[1]"), "RC=0"),
                            (cmd.replace("pytest", "echo pytest"), "RC=0"),
                            (cmd.replace(" |", "; true |"), "RC=0"), (cmd, "x" * 131072 + "\nRC=0")):
        turn = Turn("group")
        turn.tool("terminal", {"command": command}, "ok", {"exit_code": 0, "output": output}, 1)
        assert turn.wrapper_status == "none"
    for extra in ({"session_id": "job"}, {"exit_code": 1}):
        turn = Turn("group")
        turn.tool("terminal", {"command": cmd}, "ok", {"exit_code": 0, "output": "RC=0", **extra}, 1)
        assert turn.wrapper_status == "none"


@pytest.mark.platforms("linux")
def test_unittest_grades_follow_real_direct_and_filtered_exits(tmp_path):
    (tmp_path / "test_demo.py").write_text(
        "import unittest\nclass Demo(unittest.TestCase):\n"
        "    def test_good(self): self.assertTrue(True)\n"
        "    def test_bad(self): self.fail('example')\n"
    )
    env = LocalEnvironment(cwd=str(tmp_path), timeout=30)
    try:
        for suffix, expected in (("test_demo.Demo.test_good 2>&1", "zero_exit"),
                                 ("discover -s . 2>&1|tail -n 1", "nonzero_exit")):
            command = f"python3 -m unittest {suffix}"
            result = finalize_foreground_result(
                command=command, result=env.execute(command), env=env, env_type="local",
                effective_task_id="test", task_id="test", session_id=None, session_key="test",
                workdir=str(tmp_path), command_cwd=str(tmp_path), approval_note=None,
            )
            assert json.loads(result)["exit_code"] == 0
            turn = Turn("group")
            turn.tool("terminal", {"command": command}, "ok", result, 1)
            assert turn.check_result() == (expected, None)
            assert turn.test_passes == int(expected == "zero_exit") and not turn.test_failures
            record(get_hermes_home(), turn, "completed", 1)
    finally:
        env.cleanup()
    assert all(row["verdict"] == "unrated" for row in observations(get_hermes_home()))


@pytest.mark.parametrize("command", [
    "scripts/run_tests.sh -j 3 tests/plugins", "./scripts/run_tests.sh --jobs 2 tests",
    "cd repo && PYTHONPATH= .venv/bin/python3.14 -m pytest tests -q 2>&1",
    "python -m unittest discover -s tests -v", "npx vitest run src/example.test.ts", "vitest run",
])
def test_supported_runner_forms_preserve_exit_and_later_edit_rules(command):
    for code, grade in ((0, "zero_exit"), (1, None if command.startswith("cd ") else "nonzero_exit")):
        turn = Turn("group")
        turn.tool("terminal", {"command": command}, "error" if code else "ok", {"exit_code": code}, 1)
        assert turn.check_result()[0] == grade
        if grade:
            assert turn.check_kind == "test"
            turn.tool("patch", {}, "ok", {}, 1)
            assert turn.check_result()[0] is None


@pytest.mark.parametrize("command", [
    "pytest --collect-only", "pytest --help", "pytest -j 2", "pytest -q; true",
    "python -m unittest -s tests", "python -m unittest discover -s --help",
    "scripts/run_tests.sh -j 0", "scripts/run_tests.sh -j", "scripts/run_tests.sh -j 2 --help",
    "vitest run --version", "npx vitest run -v", "vitest run | tail", "unittest discover",
])
def test_ambiguous_tests_do_not_feed_direct_exit_counts(command):
    turn = Turn("group")
    turn.tool("terminal", {"command": command}, "ok", {"exit_code": 0}, 1)
    assert turn.check_result()[0] is None
    assert turn.test_passes == turn.test_failures == 0


def test_weekly_runner_mentions_are_content_free_and_exclude_completed_checks():
    home = get_hermes_home()
    for command, options, extra in (
        ("pytest", {"background": True}, {}),
        ("pytest", {}, {"session_id": "private-job"}),
        ("pytest", {}, {"exit_code": None}),
        ("pytest", {}, {"cwd_fallback": "private-directory"}),
        ("pytest", {}, {"error": "private-error"}),
        ("pytest", {}, {"executed": False}),
        ("pytest -q | tail", {}, {}),
        ("pytest; echo done", {}, {}),
        ("echo pytest", {}, {}),
    ):
        turn = Turn("group")
        turn.tool("terminal", {"command": command, **options}, "ok", {"exit_code": 0, **extra}, 1)
        assert turn.check_result() == (None, "runner_mention_only")
        assert turn.test_passes == turn.test_failures == 0
        record(home, turn, "completed", 1)
    turn.tool("terminal", {"command": "pytest"}, "ok", {"exit_code": 0}, 1)
    record(home, turn, "completed", 1)
    with database(home) as conn:
        conn.execute("DELETE FROM runner_mentions WHERE turn_id = 9")
        assert "private-" not in "\n".join(conn.iterdump())
    current = ledger._weekly(home, SimpleNamespace(skill=None))["current"]
    assert current["runner_mentions"] == {
        "background": 1, "no_exit": 2, "invalid_result": 3, "pipeline": 1, "compound": 1, "unmeasured": 1,
    }
    assert current["check_coverage"]["graded"] == 1
    assert sum(current["runner_mentions"].values()) == 9


@pytest.mark.platforms("linux")
def test_foreground_pipeline_preserves_the_compiler_exit_through_the_terminal(tmp_path):
    (tmp_path / "good.py").write_text("value = 1\n")
    (tmp_path / "bad.py").write_text("value =\n")
    env = LocalEnvironment(cwd=str(tmp_path), timeout=30)
    try:
        for filename, expected in (("good.py", 0), ("bad.py", 1)):
            command = f"cd . && python3 -m py_compile {filename} 2>&1 | tail -n 1"
            raw = env.execute(command)
            result = finalize_foreground_result(
                command=command, result=raw, env=env, env_type="local", effective_task_id="test",
                task_id="test", session_id=None, session_key="test", workdir=str(tmp_path),
                command_cwd=str(tmp_path), approval_note=None,
            )
            payload = json.loads(result)
            assert payload["exit_code"] == 0
            assert payload["pipeline_status"] == [expected, 0]
            turn = Turn("group")
            turn.tool("terminal", {"command": command}, "ok", result, 1)
            record(get_hermes_home(), turn, "completed", 1)
    finally:
        env.cleanup()
    failed, passed = observations(get_hermes_home())
    assert failed["check_grade"] == "nonzero_exit" and passed["check_grade"] == "zero_exit"
    assert failed["check_kind"] == passed["check_kind"] == "compile"
    assert failed["verdict"] == passed["verdict"] == "unrated"


@pytest.mark.parametrize("stages", [None, [], [0], [0, 0, 0], [False, 0], [1, False],
                                    [0, 1], [124, 0], [141, 0], [-1, 0], ["0", 0], "00"])
def test_pipeline_requires_two_valid_statuses_and_a_clean_filter(stages):
    turn = Turn("group")
    turn.tool("terminal", {"command": "pytest | tail"}, "ok",
              {"exit_code": 0, "pipeline_status": stages, "output": "4 passed in 0.12s"}, 1)
    assert turn.check_result()[0] is None
    assert turn.test_passes == turn.test_failures == 0


@pytest.mark.parametrize(("check", "kind"), [
    ("/usr/bin/python3 -m pytest tests -q --no-header -x", "test"),
    ("go test ./... -run TestReport -count=1 -v", "test"),
    ("ruff check --select F401,F821 src", "lint"),
    ("ruff check . --statistics", "lint"),
    ("go test -list TestReport", None),
    ("go test -run -count=1", None),
    ("ruff check --select F401 --fix src", None),
    ("pytest -x --collect-only", None),
])
def test_check_options_are_specific_to_the_runner(check, kind):
    turn = Turn("group")
    turn.tool("terminal", {"command": f"cd project && {check} 2>&1 | tail -10"}, "ok",
              {"exit_code": 0, "pipeline_status": [0, 0]}, 1)
    assert turn.check_result()[0] == ("zero_exit" if kind else None)
    if kind:
        assert turn.check_kind == kind


def test_pipeline_grade_still_requires_a_final_ordinary_check():
    result = {"exit_code": 0, "pipeline_status": [1, 0], "output": "4 passed in 0.12s"}
    for command in ("echo pytest | tail", "pytest --collect-only | tail", "pytest | head | tail",
                    "false; pytest | tail", "pytest | tail; true", "pytest | tail -f"):
        turn = Turn("group")
        turn.tool("terminal", {"command": command}, "ok", result, 1)
        assert turn.check_result()[0] is None
    command = "cd project && pytest -q 2>&1 | tail"
    turn = Turn("group")
    turn.tool("terminal", {"command": command}, "ok", result, 1)
    assert turn.check_result() == ("nonzero_exit", None)
    assert turn.test_failures == turn.test_passes == turn.command_failures == 0
    for override in ({"exit_code": 2}, {"error": "interrupted"}, {"session_id": "job"}, {"cwd_fallback": "other"}):
        ambiguous = Turn("group")
        ambiguous.tool("terminal", {"command": command}, "ok", {**result, **override}, 1)
        assert ambiguous.check_result()[0] is None
    pipefail = Turn("group")
    pipefail.tool("terminal", {"command": command}, "error", {**result, "exit_code": 1}, 1)
    assert pipefail.check_result()[0] == "nonzero_exit" and pipefail.command_failures == 1
    turn.tool("terminal", {"command": "pytest"}, "ok", {"exit_code": 0}, 1)
    assert turn.check_result() == (None, "mixed_exits")


def test_filtered_check_does_not_infer_proof_evidence_from_output():
    command = "cd project && lake env lean Main.lean 2>&1 | head -20"
    turn = Turn("group")
    turn.tool("terminal", {"command": command}, "ok",
              {"exit_code": 0, "pipeline_status": [0, 0], "output": "'cached' does not depend on any axioms"}, 1)
    assert turn.check_result() == ("zero_exit", None)
    assert turn.lean.checks_zero_exit == 1 and turn.lean.checks_unknown_exit == 0
    assert turn.lean.axiom_reports == 0
    turn.tool("patch", {}, "ok", {}, 1)
    assert turn.check_result() == (None, "later_tool")


def test_pipeline_output_supplements_but_never_grades_or_reviews():
    home = get_hermes_home()
    observer = Observer()
    commands = [
        ("cd private-dir && python3 -m unittest discover; echo done", "Ran 3 tests in 0.013s\n\nOK\ndone"),
        ("npx vitest run 2>&1 | tail -5", " Test Files  1 failed (1)\n      Tests  1 failed | 2 passed (3)"),
        ("go test ./... | tail", "ok  \tprivate-module\t0.012s\nFAIL\tprivate-module/sub\t0.01s"),
        ("pytest -q", "2 passed in 0.12s"),
    ]
    for command, output in commands:
        observer.begin(turn_id="demo")
        observer.tool(turn_id="demo", tool_name="terminal", status="ok", args={"command": command},
                      result=json.dumps({"exit_code": 0, "output": output}))
        observer.end(turn_id="demo", completed=True)
    rows = observations(home)
    assert [r["test_output"] for r in rows] == ["pass_seen", "mixed", "failure_seen", "pass_seen"]
    assert all(r["verdict"] == "unrated" for r in rows)
    assert [r["check_grade"] for r in rows] == ["zero_exit", "ungraded", "ungraded", "ungraded"]
    current = ledger._weekly(home, SimpleNamespace(skill=None))["current"]
    assert current["test_output"] == {
        "completed": 4, "pass_seen": 2, "failure_seen": 1, "mixed": 1, "additional_ungraded": 3,
    }
    assert current["check_coverage"]["graded"] == 1
    assert b"private-" not in (home / "experience-ledger" / "turns.sqlite3").read_bytes()
    with database(home) as conn:
        conn.execute("DELETE FROM turns")
        assert conn.execute("SELECT count(*) FROM test_output").fetchone()[0] == 0


@pytest.mark.parametrize(("command", "output"), [
    ("grep unittest private-file", "Ran 1 test in 0.01s\n\nOK"),
    ("echo pytest", "1 passed in 0.2s"),
    ("pytest | tail", "1 passed"),
    ("python -m unittest", "Ran 0 tests in 0.01s\n\nOK"),
    ("python -m unittest", "Ran 2 tests in 0.01s\n\nOK (skipped=2)"),
    ("go test ./...", "?  example  [no test files]"),
    ("vitest run", "Tests  1 passed (1)"),
    pytest.param("pytest", "x" * 131073 + "\n2 passed in 0.12s", id="oversized"),
    ("pytest | tail; echo fake", "1 passed in 0.2s"),
    ("vitest run", " Test Files  1 passed (1)\n      Tests  1 passed (2)"),
])
def test_incidental_or_incomplete_output_is_ignored(command, output):
    turn = Turn("demo")
    turn.tool("terminal", {"command": command}, "ok", {"exit_code": 0, "output": output}, 1)
    record(get_hermes_home(), turn, "completed", 1)
    assert observations(get_hermes_home())[0]["test_output"] == "none"


def test_coverage_counts_only_instrumented_completed_turns():
    home = get_hermes_home()
    record(home, Turn("old"), "completed", 1)
    with database(home) as conn:
        conn.execute("DROP TABLE check_coverage")  # simulate the previous schema
    record(home, Turn("interrupted"), "interrupted", 1)
    report = ledger._weekly(home, SimpleNamespace(skill=None))
    assert report["current"]["check_coverage"]["rate"] is None
    for command in ("pytest -q", "cd private-dir && pytest | tail", "echo hello",
                    "python -m unittest; echo done", "pytest --collect-only"):
        turn = Turn("group")
        turn.tool("terminal", {"command": command}, "ok", {"exit_code": 0}, 1)
        record(home, turn, "completed", 1)
    rate(home, 3, "rejected")
    report = ledger._weekly(home, SimpleNamespace(skill=None))
    assert report["current"]["check_coverage"] == {
        "completed": 5, "graded": 1, "rate": 0.2, "graded_reviewed": 1,
        "ungraded_reasons": {"no_runner_observed": 1, "runner_mention_only": 2, "unsupported_check": 1},
    }
    assert report["previous"]["check_coverage"]["completed"] == 0
    assert b"private-dir" not in (home / "experience-ledger" / "turns.sqlite3").read_bytes()
    with database(home) as conn:
        conn.execute("DELETE FROM turns")
        assert conn.execute("SELECT count(*) FROM check_coverage").fetchone()[0] == 0


def test_coverage_distinguishes_later_tools_mixed_exits_and_errors():
    home = get_hermes_home()
    for case in ("later_tool", "mixed_exits", "prior_error"):
        turn = Turn("group")
        if case == "prior_error":
            turn.tool("terminal", {"command": "false"}, "error", {"exit_code": 1}, 1)
        turn.tool("terminal", {"command": "pytest"}, "ok", {"exit_code": 0}, 1)
        if case == "later_tool":
            turn.tool("patch", {}, "ok", {}, 1)
        if case == "mixed_exits":
            turn.tool("terminal", {"command": "pytest"}, "error", {"exit_code": 1}, 1)
        record(home, turn, "completed", 1)
    current = ledger._weekly(home, SimpleNamespace(skill=None))["current"]
    assert current["check_coverage"]["ungraded_reasons"] == {
        "later_tool": 1, "mixed_exits": 1, "prior_error": 1,
    }
    assert current["check_coverage"]["rate"] == 0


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


def test_recurring_signals_require_distinct_turns_and_groups():
    home = get_hermes_home()
    assert patterns(home)["findings"] == []
    for group in ("first", "first", "first"):
        record(home, Turn(group, calls=6, errors=4, command_failures=2, failures=Counter(arguments=2, prerequisite=2), reads=4, repeats=2,
                          test_failures=1), "failed", 100)
    record(home, Turn("other", reads=3, repeats=2, errors=2, test_failures=1), "interrupted", 100)
    record(home, Turn("other", reads=2, repeats=1, test_failures=1, test_passes=1), "completed", 100)
    assert status(home)["recurring_patterns"] == []
    record(home, Turn("other", errors=4, command_failures=2, failures=Counter(arguments=2, prerequisite=2), reads=3, repeats=2,
                      test_failures=2), "failed", 100)
    report = patterns(home)
    assert report["eligible_turns"] == 5
    findings = {item["signal"]: item for item in report["findings"]}
    assert set(findings) == {"failed_turns", "multiple_tool_errors", "multiple_nonzero_exits",
                             "repeated_reads", "only_nonzero_test_exits"}
    assert findings["only_nonzero_test_exits"]["eligible_turns"] == 5
    for item in findings.values():
        assert item["affected_turns"] == 4
        assert item["affected_session_groups"] == 2
        assert item["operator_outcomes"]["unrated"] == 4
        assert item["latest_observation_ids"] == [6, 3, 2, 1]


def test_operator_reassessment_and_expiry_recompute_patterns():
    home = get_hermes_home()
    for group in ("a", "b", "c", "d"):
        record(home, Turn(group), "completed", 10)
    for number in (1, 2):
        rate(home, number, "needs_correction")
    assert patterns(home)["findings"] == []
    rate(home, 3, "rejected")
    rate(home, 4, "verified")
    for _ in range(21):
        record(home, Turn("private-group"), "completed", 10)
    finding, = patterns(home)["findings"]
    assert finding["signal"] == "operator_corrections"
    assert (finding["affected_turns"], finding["eligible_turns"]) == (3, 4)
    assert observations(home, 3)[0]["verdict"] == "rejected"
    rate(home, 3, "verified")
    assert patterns(home)["findings"] == []
    rate(home, 3, "rejected")
    with database(home) as conn:
        conn.execute("UPDATE turns SET recorded = 0 WHERE id = 1")
    assert patterns(home)["findings"] == []
    assert observations(home, 1) == []
