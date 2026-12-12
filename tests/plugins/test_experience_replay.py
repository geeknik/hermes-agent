"""Paired replay through plugin registration and the host completion facade."""

import argparse
import json
import sys
from types import SimpleNamespace

import pytest

from agent.plugin_llm import _TrustPolicy, make_plugin_llm_for_test
from hermes_constants import get_hermes_home
from plugins.experience_ledger import Turn, register
from plugins.experience_ledger.ledger import record


@pytest.fixture
def pilot(monkeypatch, capsys):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    cli = {}
    ctx = SimpleNamespace(register_hook=lambda *args: None, register_cli_command=cli.update)
    register(ctx)
    parser = argparse.ArgumentParser()
    cli["setup_fn"](parser)

    def invoke(*args):
        cli["handler_fn"](parser.parse_args(args))
        return json.loads(capsys.readouterr().out)

    for group in ("a", "a", "b"):
        record(get_hermes_home(), Turn(group, reads=3, repeats=2), "completed", 10)
    key, = invoke("hypotheses")["created"]

    def replay(caller):
        ctx.llm = make_plugin_llm_for_test(
            plugin_id="experience_ledger", policy=_TrustPolicy("experience_ledger"), sync_caller=caller,
        )
        return invoke("replay", key, "--allow-model-calls")

    return invoke, key, replay


def response(action, model="fixture", tokens=10):
    message = SimpleNamespace(content=action)
    usage = {"prompt_tokens": tokens, "completion_tokens": 2}
    return "local", model, SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=usage)


@pytest.mark.parametrize("regress", [False, True])
def test_paired_replay_is_separate_from_operator_result(pilot, regress):
    invoke, key, replay = pilot
    starts = []
    answers = dict(basic=12, plus=19, pro=46, team=27, enterprise=31,
                   news=8103, blog=5139, docs=7042, feed=9156, shop=6427)

    def caller(messages, **kwargs):
        changed = "Reuse" in messages[0]["content"]
        question = messages[1]["content"]
        if len(messages) == 2:
            starts.append((question, changed))
        index, table = question.split("Files: ")[1].split(".")[0].split(", ")
        item = question.split("'")[1]
        value = 0 if changed and regress and item == "docs" else answers[item]
        order = [index, table] if changed else [index, table, index, table]
        actions = [f"READ {name}" for name in order] + [f"ANSWER {value}"]
        return response(actions[len(messages) // 2 - 1])

    report = replay(caller)["replay"]
    assert len(starts) == 20
    assert [flag for _, flag in starts] == [False, True, True, False] * 5
    assert report["counts"] == {
        "pairs": 10, "projects": 2, "baseline_hits": 10, "candidate_hits": 0,
        "regressions": int(regress), "baseline_tokens": 600, "candidate_tokens": 360,
    }
    assert report["state"] == ("rejected" if regress else "passed")
    assert report["baseline_correct"] == 10
    assert report["candidate_correct"] == 10 - int(regress)
    history = invoke("history")
    assert history["replays"] == {key: report}
    assert history["hypotheses"][0]["state"] == "proposed"
    with pytest.raises(SystemExit, match="already recorded"):
        replay(caller)
    assert len(starts) == 20


def test_invalid_runs_release_reservation_without_recording(pilot, monkeypatch):
    invoke, key, replay = pilot
    with pytest.raises(SystemExit, match="metering"):
        replay(lambda **kw: response("READ plans", tokens=0))
    with pytest.raises(SystemExit, match="changed"):
        replay(lambda messages, **kw: response("READ plans", model=str(len(messages))))
    with pytest.raises(SystemExit, match="eligible"):
        replay(lambda **kw: response("READ ../../private"))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    with pytest.raises(SystemExit, match="interactive"):
        replay(lambda **kw: pytest.fail("unexpected call"))
    assert invoke("history")["replays"] == {}
    assert invoke("hypotheses")["pending"][0]["id"] == key


def test_provider_failure_is_sanitized_and_nested_replay_blocked(pilot):
    invoke, key, replay = pilot
    blocked = []

    def caller(**kwargs):
        with pytest.raises(SystemExit, match="already running"):
            replay(lambda **kw: pytest.fail("duplicate provider call"))
        blocked.append(True)
        raise RuntimeError("private provider response")

    with pytest.raises(SystemExit, match="^Replay model request failed$"):
        replay(caller)
    assert blocked == [True]
    assert key not in invoke("history")["replays"]
