"""Legacy desktop diagnostics requests must not collect or send any logs."""

from unittest.mock import Mock

from tui_gateway import server


def test_legacy_client_cannot_upload_logs(monkeypatch):
    collect = Mock(return_value={})
    send = Mock(side_effect=AssertionError("unexpected network access"))
    monkeypatch.setattr("hermes_cli.debug.collect_share_bundle", collect)
    monkeypatch.setattr("urllib.request.urlopen", send)
    response = server._methods["diagnostics.share_nous"](
        "rid", {"error_context": "private context", "extra_files": {"logs": "private text"}}
    )
    assert response["result"]["ok"] is False
    assert "disabled" in response["result"]["error"]
    assert "private" not in str(response)
    collect.assert_not_called()
    send.assert_not_called()
