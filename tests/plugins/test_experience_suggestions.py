import argparse
import json

from plugins.experience_ledger import ledger

_INFO = "2026-12-18 22:01:52,912 INFO "
_EVENT = _INFO + "agent.prompt_suggestion: suggestion_metric event="
_CLI = _INFO + "hermes_cli.prompt_suggestion: suggestion_metric event="


def test_suggestions_separates_generation_scoring_and_cli_insertion(tmp_path, monkeypatch, capsys):
    home = tmp_path / "profile"
    monkeypatch.setattr(ledger, "get_hermes_home", lambda: home)
    logs = home / "logs"
    logs.mkdir(parents=True)
    data = "\n".join([
        _INFO + "agent.side_question_request: prompt_suggestion plugin=? outcome=ok calls=1 "
        "in=3129 cache_read=259072 cache_write=0 out=11 latency=2.3s",
        _INFO + "agent.prompt_suggestion: prompt suggestion dropped (no answer, 4 chars)",
        *(_EVENT + event for event in ("published", "published", "exact", "extended", "missed")),
        _CLI + "shown chars=24", _CLI + "accepted chars=24", _CLI + "accepted chars=24",
        _CLI + "dismissed chars=24", _CLI + "accepted chars=24 private",
        "private " + _EVENT + "missed", _EVENT + "private", _CLI + "accepted chars=999999",
    ]) + "\n"
    (logs / "agent.log").write_text(data)
    parser = argparse.ArgumentParser()
    ledger.setup_parser(parser)
    ledger.run_command(parser.parse_args(["suggestions"]))
    output = capsys.readouterr().out
    assert "private" not in output
    report = json.loads(output)
    assert report["generation"] == {
        "outcomes": {"ok": 1}, "calls": 1, "input_tokens": 3129, "cache_read_tokens": 259072,
        "cache_write_tokens": 0, "output_tokens": 11, "mean_latency_seconds": 2.3, "dropped": 1,
    }
    assert report["prediction"] == {
        "published": 2, "exact": 1, "extended": 1, "missed": 1, "scored": 3, "match_rate": 2 / 3,
    }
    assert report["classic_cli"] == {"shown": 1, "accepted": 2, "dismissed": 1, "inserted_chars": 48}
    assert (logs / "agent.log").read_text() == data
    assert list(home.iterdir()) == [logs]


def test_suggestions_restricts_input_and_ignores_both_partial_lines(tmp_path, monkeypatch):
    from plugins.experience_ledger import suggestions

    logs = tmp_path / "logs"
    logs.mkdir()
    path = logs / "agent.log"
    assert suggestions.report(tmp_path)["coverage"]["status"] == "missing"
    data = _EVENT + "exact\n" + _EVENT + "published\n" + _EVENT + "missed"
    monkeypatch.setattr(suggestions, "_LIMIT", len(data))
    path.write_bytes(("prefix" + data).encode())
    report = suggestions.report(tmp_path)
    assert report["coverage"]["truncated"]
    assert report["coverage"]["partial_line"]
    assert report["prediction"]["published"] == 1
    assert report["prediction"]["match_rate"] is None
    assert report["generation"]["mean_latency_seconds"] is None
    path.rename(tmp_path / "outside")
    path.symlink_to(tmp_path / "outside")
    assert suggestions.report(tmp_path)["coverage"]["status"] == "unavailable"
