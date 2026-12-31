"""Exercise routing and scoring without a profile or a model."""

import json

import pytest

from evals import skill_selection as routing


def test_synthetic_pairs_use_the_same_catalog_in_each_width():
    cases = routing._cases()
    names = {case.expected for case in cases} - {routing.NONE}
    catalog = [{"name": name, "description": "private sample " * 12} for name in names]
    prompts = list(routing.prompts(catalog))
    report = routing.evaluate(catalog)
    assert report["method"] == "lexical"
    assert list(dict.fromkeys(width for _, width, _ in prompts)) == [60, 96, 120]
    for width, scores in report["widths"].items():
        group = [(key, text) for key, w, text in prompts if w == width]
        assert len(group) == 2 * len(names)
        assert {key for key, _ in group} == {
            f"{name}:{kind}" for name in names for kind in ("positive", "negative")
        }
        assert len({text.split("\nTask\n")[0] for _, text in group}) == 1
        assert scores["prompt_chars_total"] == sum(len(text) for _, text in group)
        assert scores["positive_top1"]["cases"] == scores["negative_abstention"]["cases"]
    assert report["widths"][60]["index_chars"] < report["widths"][96]["index_chars"]
    assert "private sample" not in json.dumps(report)
    with pytest.raises(ValueError):
        routing.evaluate(catalog[:-1])
    with pytest.raises(ValueError):
        routing.evaluate(catalog + [catalog[0]])


def test_clipping_changes_lexical_signal_and_ties_abstain(monkeypatch):
    cases = [
        routing.Case("p", "eigenvectors", "algebra"),
        routing.Case("n", "private", "NONE"),
    ]
    monkeypatch.setattr(routing, "_cases", lambda: cases)
    catalog = [
        {"name": "algebra", "description": "private " * 8 + "eigenvectors"},
        {"name": "calculus", "description": "private"},
    ]
    results = routing.evaluate(catalog)["widths"]
    assert results[60]["positive_top1"]["correct"] == 0
    assert results[96]["positive_top1"]["gained_vs_60"] == 1
    assert results[96]["negative_abstention"]["correct"] == 1


def test_partial_predictions_keep_fixed_denominators_and_pair_only_valid_choices(monkeypatch):
    cases = [
        routing.Case("p", "positive", "algebra"),
        routing.Case("n", "negative", "NONE"),
    ]
    monkeypatch.setattr(routing, "_cases", lambda: cases)
    catalog = [{"name": "algebra", "description": "private"}]
    rows = [
        {"id": "p", "width": 60, "choice": "  algebra\n"},
        {"id": "p", "width": 96, "choice": "NONE"},
        {"id": "n", "width": 60, "choice": "NONE because..."},
        {"id": "n", "width": 96, "choice": "NONE"},
    ]
    report = routing.evaluate(catalog, rows)
    results = report["widths"]
    assert report["method"] == "supplied_predictions"
    assert results[60]["positive_top1"]["correct"] == 1
    assert results[96]["positive_top1"]["lost_vs_60"] == 1
    assert results[60]["negative_abstention"]["valid"] == 0
    assert results[96]["negative_abstention"]["correct"] == 1
    assert results[96]["negative_abstention"]["paired_valid_vs_60"] == 0
    assert results[120]["positive_top1"]["cases"] == 1
    assert results[120]["positive_top1"]["received"] == 0
    assert results[120]["negative_abstention"]["correct"] == 0
    assert "because" not in json.dumps(report)
    for bad in (rows[0], dict(rows[0], width=61), dict(rows[0], id="unknown")):
        with pytest.raises(ValueError):
            routing.evaluate(catalog, [rows[0], bad])
