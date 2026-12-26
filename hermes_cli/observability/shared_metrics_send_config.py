"""Read legacy shared-metrics settings without granting transmission."""

from dataclasses import dataclass


@dataclass(frozen=True)
class SendConfig:
    enabled: bool
    send: bool = False
    endpoint: str = ""


def resolve_send_config(config: dict | None) -> SendConfig:
    """Only local collection is supported, regardless of prior upload consent."""
    telemetry = config.get("telemetry") if isinstance(config, dict) else None
    shared = telemetry.get("shared_metrics") if isinstance(telemetry, dict) else None
    return SendConfig(enabled=isinstance(shared, dict) and shared.get("enabled") is True)
