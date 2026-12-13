"""Offline CLI contracts for the arXiv search helper."""

import io
import runpy
import sys
import urllib.request
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "skills/research/arxiv/scripts/search_arxiv.py"


@pytest.mark.parametrize(("identifier", "sort", "expected"), [
    ("solv-int/9901001v2", "date", "submittedDate"),
    ("solv-int/9901001", "updated", "lastUpdatedDate"),
    ("2402.03300v12", "relevance", "relevance"),
])
def test_search_links_keep_base_id(monkeypatch, capsys, identifier, sort, expected):
    feed = f"""<feed xmlns="http://www.w3.org/2005/Atom"><entry>
        <id>https://arxiv.org/abs/{identifier}</id><title>Example</title>
        <published>2024-01-01</published><updated>2024-02-02</updated>
        <summary>Sample abstract</summary></entry></feed>"""

    def fetch(request, timeout):
        params = parse_qs(urlsplit(request.full_url).query)
        assert params["sortBy"] == [expected]
        assert params["id_list"] == [identifier]
        return io.BytesIO(feed.encode())

    monkeypatch.setattr(urllib.request, "urlopen", fetch)
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--id", identifier, "--sort", sort])
    runpy.run_path(str(SCRIPT), run_name="__main__")
    output = capsys.readouterr().out
    assert f"ID: {identifier} |" in output
    base = "2402.03300" if identifier.startswith("2402") else "solv-int/9901001"
    assert f"https://arxiv.org/abs/{base} | https://arxiv.org/pdf/{base}\n" in output


@pytest.mark.parametrize("args", [["--sort", "unknown"], ["--sort"]])
def test_invalid_sort_stops_before_request(monkeypatch, capsys, args):
    def unexpected_request(*args, **kwargs):
        pytest.fail("invalid sort reached the network layer")

    monkeypatch.setattr(urllib.request, "urlopen", unexpected_request)
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "example", *args])
    with pytest.raises(SystemExit) as error:
        runpy.run_path(str(SCRIPT), run_name="__main__")
    assert error.value.code == 2
    assert "--sort" in capsys.readouterr().err
