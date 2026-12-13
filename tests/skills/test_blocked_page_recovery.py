"""Public URL disclosure contracts for blocked-page recovery (#2)."""

import importlib
import json
import socket
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest


@pytest.fixture
def recovery(monkeypatch):
    scripts = Path(__file__).resolve().parents[2] / "skills/web/blocked-page-recovery/scripts"
    monkeypatch.syspath_prepend(str(scripts))
    monkeypatch.delitem(sys.modules, "recover_page", raising=False)
    module = importlib.import_module("recover_page")
    monkeypatch.setattr(module, "ROUTES", (Mock(return_value=None),))
    yield module
    sys.modules.pop("recover_page", None)


@pytest.mark.parametrize("url,flags", [
    ("https://example.com/article", []),
    ("https://example.com/?signature=private", ["--public-url"]),
    ("https://example.com/#private", ["--public-url"]),
    ("https://name:private@example.com/", ["--public-url"]),
    ("https://intranet/private", ["--public-url"]),
    ("https://wiki.local/private", ["--public-url"]),
    ("http://127.0.0.1/private", ["--public-url"]),
    ("http://[::1]/private", ["--public-url"]),
    ("https://[broken/private", ["--public-url"]),
    ("https://example.com:bad/private", ["--public-url"]),
    ("https://example.com/private\npath", ["--public-url"]),
    ("https://example.com/private;session=id", ["--public-url"]),
    ("https://example.com/%3Ftoken%3Dprivate", ["--public-url"]),
    ("file:///private", ["--public-url"]),
])
def test_disclosure_refused_before_lookup(recovery, url, flags, monkeypatch, capsys):
    lookup = Mock(return_value=[])
    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    monkeypatch.setattr(sys, "argv", ["recover_page.py", url, "--json", *flags])
    assert recovery.main() == 2
    captured = capsys.readouterr()
    assert not captured.out and "private" not in captured.err and url not in captured.err
    lookup.assert_not_called()
    recovery.ROUTES[0].assert_not_called()


@pytest.mark.parametrize("addresses", [
    [], ["10.0.0.1"], ["8.8.8.8", "fd00::1"], ["224.0.0.1"], ["100.64.0.1"],
])
def test_all_addresses_must_be_public(recovery, addresses, monkeypatch):
    records = [(0, 0, 0, "", (address, 0)) for address in addresses]
    monkeypatch.setattr(socket, "getaddrinfo", Mock(return_value=records))
    with pytest.raises(ValueError):
        recovery.recover("https://example.com/article", public_url=True)
    recovery.ROUTES[0].assert_not_called()


def test_public_target_requires_confirmation_and_resolution(recovery, monkeypatch):
    url = "https://example.com/news/story.html"
    lookup = Mock(side_effect=OSError)
    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    with pytest.raises(ValueError):
        recovery.recover(url)
    lookup.assert_not_called()
    with pytest.raises(ValueError):
        recovery.recover(url, public_url=True)
    recovery.ROUTES[0].assert_not_called()
    lookup.side_effect = None
    lookup.return_value = [(0, 0, 0, "", ("8.8.8.8", 0))]
    assert recovery.recover(url, 12, public_url=True) is None
    recovery.ROUTES[0].assert_called_once_with(url, 12)


def test_confirmed_cli_skips_rate_limit_body(recovery, monkeypatch, capsys):
    url = "https://example.com/news"
    monkeypatch.setattr(sys, "argv", ["recover_page.py", "--public-url", url, "--json"])
    records = [(0, 0, 0, "", ("8.8.8.8", 0))]
    monkeypatch.setattr(socket, "getaddrinfo", Mock(return_value=records))
    monkeypatch.setattr(recovery, "ROUTES", (recovery.try_archive_today,))
    fetch = Mock(side_effect=[(429, b"rate limit" * 500), (200, b"article" * 600)])
    monkeypatch.setattr(recovery, "_fetch", fetch)

    assert recovery.main() == 0
    metadata = json.loads(capsys.readouterr().out)
    assert metadata["source_url"] == "https://archive.md/newest/" + url
    assert metadata["provenance"] == "snapshot"
    assert metadata["body_bytes"] == 4200
