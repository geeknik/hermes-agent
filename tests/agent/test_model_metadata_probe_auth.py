"""Metadata probes authenticate the way the configured route authenticates that exact URL (#75479, #158099, #148852)."""

import http.server
import threading

import pytest

from agent.auxiliary_client import reset_runtime_main, set_runtime_main
from agent.model_metadata import get_model_context_length
from hermes_cli.config import save_config

KEY = "sk-probe-test-0001"


@pytest.fixture()
def gated_server():
    """An OpenAI-compatible endpoint that lists its models only to a request carrying the expected auth."""
    seen: list[tuple[int, str, str, str]] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_GET(self):
            auth, gateway = self.headers.get("Authorization", ""), self.headers.get("api-key", "")
            seen.append((self.server.server_port, self.path, auth, gateway))
            if self.path != "/v1/models" or not (auth == f"Bearer {KEY}" or gateway == "gw-secret"):
                self.send_response(401 if self.path == "/v1/models" else 404)
                self.end_headers()
                return
            body = b'{"data": [{"id": "probe-model", "context_length": 123456}]}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

    servers = [http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler) for _ in range(2)]
    for server in servers:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    yield [f"http://127.0.0.1:{s.server_port}/v1" for s in servers], seen
    for server in servers:
        server.shutdown()


def test_keyless_caller_probes_the_configured_endpoint_with_its_key(gated_server):
    """A caller that drops the key (a restored session, pricing) still reads the window, and an
    endpoint the config does not own never receives that key."""
    (configured, other), seen = gated_server
    save_config({"model": {"provider": "custom", "base_url": configured, "api_key": KEY, "default": "probe-model"}})

    assert get_model_context_length("probe-model", base_url=configured, api_key="", provider="custom") == 123456
    assert get_model_context_length("probe-model", base_url=other, api_key="", provider="custom") != 123456
    other_port = int(other.rsplit(":", 1)[1].split("/")[0])
    assert {auth for port, _path, auth, _gw in seen if port == other_port} == {""}


def test_main_endpoint_default_headers_ride_its_metadata_probe(gated_server):
    """A gateway that authenticates with a configured header (``model.default_headers``) answers the probe."""
    (configured, _other), seen = gated_server
    save_config({"model": {"provider": "custom", "base_url": configured, "api_key": "backend-key",
                           "default": "probe-model", "default_headers": {"api-key": "gw-secret"}}})

    assert get_model_context_length("probe-model", base_url=configured, api_key="backend-key", provider="custom") == 123456
    assert any(entry[1:] == ("/v1/models", "Bearer backend-key", "gw-secret") for entry in seen)


def _port(url: str) -> int:
    return int(url.rsplit(":", 1)[1].split("/")[0])


def test_live_lookup_failure_keeps_probe_keyless_and_logs_no_secrets(monkeypatch, caplog):
    from agent.model_metadata_auth import probe_api_key

    url = "https://example.invalid/v1?token=endpoint-marker"
    save_config({"model": {"provider": "custom", "base_url": url, "api_key": KEY}})

    def unavailable(name):
        raise RuntimeError("lookup-marker")

    monkeypatch.setattr("agent.auxiliary_client._runtime_main_value", unavailable)
    with caplog.at_level("DEBUG", logger="agent.model_metadata_auth"):
        assert probe_api_key("", url) == ""
    assert "Live runtime lookup failed" in caplog.text
    assert "endpoint-marker" not in caplog.text
    assert "lookup-marker" not in caplog.text


def test_no_saved_key_goes_beside_a_live_credential_source(gated_server):
    """A live main runtime that authenticates the endpoint with a credential source (key_cmd, Entra ID)
    owns it: a keyless probe sends neither the saved key nor a minted token, yet keeps the configured
    headers; another configured endpoint keeps its own key."""
    from agent.model_metadata_auth import _same_endpoint, probe_api_key, probe_headers

    (configured, other), seen = gated_server
    save_config({
        "model": {"provider": "custom", "base_url": configured, "api_key": KEY, "default": "probe-model",
                  "default_headers": {"api-key": "gw-tag"}},
        "providers": {"owned": {"base_url": configured, "api_key": KEY, "extra_headers": {"X-Owned": "1"}}},
    })

    minted = []

    def token_source():
        minted.append(1)
        return "minted-token"

    token = set_runtime_main("custom", "probe-model", base_url=configured, api_key=token_source)
    try:
        assert get_model_context_length("probe-model", base_url=configured, api_key="", provider="custom") != 123456
        # Canonicalized host case, default port, trailing /v1, and query params all match the same endpoint.
        assert _same_endpoint("https://my-res.services.ai.azure.com/openai/v1/", "https://My-Res.Services.AI.Azure.COM:443/openai/v1?api-version=2024-06-01")
        assert _same_endpoint(configured.removesuffix("/v1"), configured)
        assert probe_api_key("", f"{configured}?api-version=2024-06-01") == ""
        assert probe_headers("", configured) == {"api-key": "gw-tag", "X-Owned": "1"}
    finally:
        reset_runtime_main(token)
    assert minted == []
    probes = [(auth, gw) for port, path, auth, gw in seen if port == _port(configured) and path == "/v1/models"]
    assert probes and set(probes) == {("", "gw-tag")}

    save_config({"model": {"provider": "custom", "base_url": other, "api_key": KEY, "default": "probe-model"}})
    token = set_runtime_main("custom", "probe-model", base_url=configured, api_key=token_source)
    try:
        assert get_model_context_length("probe-model", base_url=other, api_key="", provider="custom") == 123456
    finally:
        reset_runtime_main(token)
    assert minted == []


def test_entra_id_main_endpoint_probe_sends_no_leftover_key(gated_server):
    """Azure Foundry under ``auth_mode: entra_id`` authenticates with a minted token, so a cold probe
    (no live runtime) never sends a leftover ``model.api_key`` — including via ``main_endpoint_key_for``
    and ``main_endpoint_pricing_key``."""
    from agent.aux_accounting import main_endpoint_pricing_key
    from hermes_cli.runtime_provider_custom import main_endpoint_key_for

    (configured, _other), seen = gated_server
    model_cfg = {"provider": "azure-foundry", "base_url": configured, "api_key": KEY,
                 "auth_mode": "entra_id", "default": "probe-model"}
    save_config({"model": model_cfg})

    assert main_endpoint_key_for(model_cfg, configured) == ""
    assert main_endpoint_pricing_key(configured) is None
    assert get_model_context_length("probe-model", base_url=configured, api_key="", provider="azure-foundry") != 123456
    probes = [auth for port, path, auth, _gw in seen if port == _port(configured) and path == "/v1/models"]
    assert probes and set(probes) == {""}


def test_config_lookup_failure_omits_sensitive_details_from_probe_log(monkeypatch, caplog):
    from agent.model_metadata_auth import probe_headers

    def unavailable():
        raise RuntimeError("config-error-marker")

    monkeypatch.setattr("agent.model_metadata_auth.load_config", unavailable)
    with caplog.at_level("DEBUG", logger="agent.model_metadata_auth"):
        assert probe_headers("", "https://example.invalid/v1?token=query-marker") == {}
    assert "Probe credential lookup failed" in caplog.text
    assert "query-marker" not in caplog.text
    assert "config-error-marker" not in caplog.text


@pytest.mark.parametrize("denied", [False, True])
def test_endpoint_probe_logs_outcome_without_credentials(monkeypatch, caplog, denied):
    import contextlib
    import httpx
    from agent import model_metadata as metadata

    endpoint = "https://marker-user:marker-password@marker-host.invalid/marker-path/v1"
    attempts = []

    def stream(url, **kwargs):
        attempts.append(url)
        if denied:
            return contextlib.nullcontext(httpx.Response(401))
        raise RuntimeError("marker-diagnostic")

    monkeypatch.setattr(metadata.model_metadata_http, "stream", stream)
    with caplog.at_level("DEBUG", logger=metadata.__name__):
        assert metadata.fetch_endpoint_model_metadata(endpoint, KEY, force_refresh=True) == {}
    assert len(attempts) == (1 if denied else 2)
    assert ("HTTP 401" if denied else "Failed to fetch model metadata") in caplog.text
    assert "marker-" not in caplog.text
    assert KEY not in caplog.text


def test_context_logs_keep_limits_without_printing_endpoint_keys(monkeypatch, caplog):
    from agent import model_metadata as metadata

    endpoint = "http://127.0.0.1:8080/marker-private/v1"
    model = "test-context-log"
    monkeypatch.setattr(metadata, "_FALLBACK_WARNED", set())
    monkeypatch.setattr(metadata, "_query_local_context_length", lambda *args, **kwargs: 8192)
    with caplog.at_level("INFO", logger=metadata.__name__):
        metadata.save_context_length(model, endpoint, 0)
        metadata.save_context_length(model, endpoint, 128000)
        assert metadata.get_cached_context_length(model, endpoint) == 128000
        assert metadata._reconcile_local_cached_context_length(model, endpoint, 128000) == 8192
        metadata._warn_context_length_fallback(model, endpoint)
    assert "128,000" in caplog.text and "8,192" in caplog.text
    assert "model.context_length" in caplog.text
    assert "marker-private" not in caplog.text


def test_aggregator_failure_still_falls_back_without_a_traceback(monkeypatch, caplog):
    from agent import model_metadata as metadata

    def fail_lookup(*args, **kwargs):
        raise RuntimeError("marker-provider-credential")

    monkeypatch.setattr("hermes_cli.moa_config.resolve_moa_preset", fail_lookup)
    with caplog.at_level("DEBUG", logger=metadata.__name__):
        assert metadata._resolve_moa_context_length("preset", []) is None
    assert "RuntimeError" in caplog.text
    assert "marker-provider-credential" not in caplog.text
