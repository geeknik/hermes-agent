"""A local export cannot start an uploader, even with old opt-in settings."""

from unittest.mock import Mock

from hermes_cli.observability import relay_shared_metrics as relay


def test_finish_hook_never_starts_upload_worker(monkeypatch):
    legacy = {"enabled": True, "send": True, "endpoint": "https://example.test/v1"}
    monkeypatch.setattr(relay, "_raw_config", lambda: {"telemetry": {"shared_metrics": legacy}})
    spawn = Mock()
    monkeypatch.setattr("agent.memory_provider.spawn_context_thread", spawn)
    runtime = object.__new__(relay._Runtime)
    runtime.subscriber = Mock()
    runtime._export()
    runtime.subscriber.store.create_and_export_package_if_due.assert_called_once()
    spawn.assert_not_called()
