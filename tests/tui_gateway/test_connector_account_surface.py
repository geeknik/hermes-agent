"""Account connector RPCs preserve local desktop context without disclosing it in the User-Agent."""

import pytest

from tests.hermes_cli.anon_portal import install_portal
from tools.connectors import live
from tools.connectors.gateway.config import session_platform
from tools.managed_gateway_identity import user_agent
from tui_gateway import server
from tui_gateway.contracts.connectors import ConnectorsListResult


@pytest.fixture
def remote_backend(monkeypatch):
    monkeypatch.delenv("HERMES_DESKTOP", raising=False)
    monkeypatch.setattr("tools.connectors.connectors_available", lambda: True)
    monkeypatch.setattr("tools.connectors.ensure_guest_identity", lambda: None)
    monkeypatch.setattr("tools.connectors.managed.ensure_guest_identity", lambda: None)
    live._open.clear()
    yield
    live._open.clear()


def _dispatch(method, params):
    return server.handle_request({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})


def test_account_reads_and_connects_keep_the_desktop_surface_local(remote_backend, monkeypatch):
    from tools.connectors.gateway.errors import GatewayUnavailable

    original = session_platform()
    agents = []

    def read_tools(slug, *, client, refresh):
        agents.append((session_platform(), user_agent()))
        raise GatewayUnavailable("gone", code="connector_not_found")

    class Client:
        def __init__(self, **_):
            pass

        def connections(self, names, **_):
            agents.append((session_platform(), user_agent()))
            return {"results": [{"connector": n, "status": "active"} for n in names]}

    monkeypatch.setattr("tools.connectors.portal.client.PortalConnectorClient.require_authentication", lambda self: None)
    monkeypatch.setattr("tools.connectors.portal.tools_cache.read_tools", read_tools)
    monkeypatch.setattr("tools.connectors.gateway.client.ConnectorClient", Client)

    assert _dispatch("connectors.tools", {"slug": "gmail", "refresh": False})["error"]["code"] == 4041
    connected = _dispatch("connectors.connect", {"owner": {"type": "account"}, "connectors": ["gmail"]})
    assert "result" in connected, connected
    assert session_platform() == original
    assert agents == [("desktop", "hermes-agent"), ("desktop", "hermes-agent")]



@pytest.mark.parametrize("token, reason", [(None, "NEEDS_NOUS_AUTH"), ("bearer", None)])
def test_a_closed_gate_asks_a_signed_out_user_to_sign_in(remote_backend, monkeypatch, token, reason):
    """Shipped Desktops need the successful empty list; the sign-in signal is an extra field they ignore."""
    monkeypatch.setattr("tools.connectors.connectors_available", lambda: False)
    monkeypatch.setattr("tools.managed_tool_gateway.peek_nous_access_token", lambda: token)

    response = _dispatch("connectors.list", {"owner": {"type": "account"}})

    result = ConnectorsListResult.model_validate(response["result"]).model_dump(mode="json")
    assert result == {"available": False, "connectors": [], "reason": reason}


@pytest.mark.parametrize("guest", [True, False])
def test_sign_in_is_asked_only_where_a_guest_is_not_allowed(monkeypatch, tmp_path, guest):
    """A signed-out user who may still get a guest identity keeps the public catalog."""
    install_portal(monkeypatch, tmp_path)
    monkeypatch.setattr("hermes_cli.anon_auth.guest_allowed", lambda *_a, **_k: guest)

    response = _dispatch("connectors.list", {"owner": {"type": "account"}})

    if guest:
        assert response["result"]["available"] is True
    else:
        assert response["result"]["reason"] == "NEEDS_NOUS_AUTH"
