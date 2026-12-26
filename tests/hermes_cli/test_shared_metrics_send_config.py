"""Migrating a profile must never reactivate usage sharing."""

import pytest

from hermes_cli.config import DEFAULT_CONFIG
from hermes_cli.observability.shared_metrics_send_config import resolve_send_config


@pytest.mark.parametrize("endpoint", ["", "https://example.test/v1", "http://127.0.0.1:8099/"])
def test_no_upload_destination_even_for_previously_opted_in_profiles(endpoint):
    legacy = {"enabled": True, "send": True, "endpoint": endpoint}
    policy = resolve_send_config({"telemetry": {"shared_metrics": legacy}})
    assert not policy.send
    assert not policy.endpoint


def test_no_default_destination():
    assert not DEFAULT_CONFIG["telemetry"]["shared_metrics"].get("endpoint")
    for config in (None, {}, DEFAULT_CONFIG, {"telemetry": "invalid"}):
        assert not resolve_send_config(config).send
