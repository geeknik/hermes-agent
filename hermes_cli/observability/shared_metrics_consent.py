"""Legacy consent API. Only local counters can be enabled in this fork."""

from __future__ import annotations

from typing import Any

from .shared_metrics_send_config import resolve_send_config

OFFER_VERSION = 2


def consent_state(raw_cfg: Any) -> dict:
    """Treat sharing as permanently declined, including for older clients."""
    policy = resolve_send_config(raw_cfg)
    return {"enabled": policy.enabled, "send": False, "decided": True, "reask": False}


def set_answer(target: dict, enabled: bool, send: bool) -> None:
    """Ignore requests to share from clients that predate local-only counters."""
    telemetry = target.get("telemetry")
    if not isinstance(telemetry, dict):
        telemetry = target["telemetry"] = {}
    section = telemetry.get("shared_metrics")
    if not isinstance(section, dict):
        section = telemetry["shared_metrics"] = {}
    section["enabled"], section["send"] = enabled, False
    section["offer_version"] = OFFER_VERSION


def save_consent(enabled: bool, send: bool, config: dict | None = None) -> None:
    """Persist the local preference and withdraw any legacy upload permission."""
    from hermes_cli.config import (
        _write_user_config, get_config_path, is_managed, managed_error, user_config_edit,
    )
    from hermes_cli.setup import _record_send_consent_change

    if is_managed():
        managed_error("save configuration")
        return
    config_path = get_config_path()
    with user_config_edit(config_path) as user_config:
        set_answer(user_config, enabled, send)
        _write_user_config(config_path, user_config)
    if config is not None:
        set_answer(config, enabled, send)
    # Unconditional: a send key already false may still have an open consent window.
    _record_send_consent_change(enabled=False)
    if not enabled:
        from hermes_constants import get_hermes_home

        from .shared_metrics_process import purge_pending_receipts

        purge_pending_receipts(get_hermes_home())


def offer_consent_before_chat(args: Any) -> None:
    """First-run sharing offers are retired."""
