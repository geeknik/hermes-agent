"""Export a real package in an upgraded profile. No socket may be opened."""

import socket
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

from hermes_cli.config import save_config
from hermes_cli.observability import relay_shared_metrics as relay
from hermes_cli.observability.shared_metrics import store as sm
from hermes_cli.observability.shared_metrics_sender import reconcile_send_consent


def test_old_consent_and_queued_data_do_not_trigger_transmission(monkeypatch):
    legacy = {"enabled": True, "send": True, "endpoint": "http://127.0.0.1:8099/metrics"}
    save_config({"telemetry": {"shared_metrics": legacy}}, strip_defaults=False)
    store = sm.SharedMetricsStore()
    now = datetime.now(UTC).replace(hour=12) - timedelta(days=2)
    monkeypatch.setattr(sm, "_utc_now", lambda: now)
    with store._write() as db:
        reconcile_send_consent(db, True, now=now - timedelta(days=1))
    store.record_client_active({"hermes_version": "1.0", "os_family": "linux",
                                "architecture": "x86_64", "install_method": "git"})
    now += timedelta(days=1)
    with store._write() as db:
        reconcile_send_consent(db, True, now=now)
    assert store.create_and_export_package_if_due()
    connect = Mock(side_effect=AssertionError("unexpected connection"))
    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(relay, "_consent_reconcile_done", False)
    relay.observe_lifecycle("unknown")
    runtime = object.__new__(relay._Runtime)
    runtime.subscriber = SimpleNamespace(store=store)
    runtime._export()
    runtime._release()
    connect.assert_not_called()
    with store._connection() as db:
        assert not db.execute("SELECT 1 FROM send_consent_windows WHERE closed_at IS NULL").fetchone()
        assert tuple(db.execute("SELECT send_attempts, sent_at FROM package_outbox").fetchone()) == (0, None)
