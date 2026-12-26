"""Local counters retain overflow and delivery history across contention and retention."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest

from hermes_cli.observability.shared_metrics import store as sm

RESOURCE = {"hermes_version": "0.13.0", "os_family": "linux", "architecture": "x86_64", "install_method": "git"}
DELIVERY = "hermes.telemetry.delivery"


@pytest.fixture
def clock(monkeypatch):
    now = [datetime(2026, 12, 1, 12, tzinfo=UTC)]
    monkeypatch.setattr(sm, "_utc_now", lambda: now[0])
    return now


@pytest.fixture
def store(tmp_path):
    return sm.SharedMetricsStore(tmp_path / "metrics.sqlite3", tmp_path / "outbox")


def _delivery(store):
    return {
        (r["period_start"], r["dimensions"]["event"]): r["value"]
        for r in store.counter_snapshot() if r["metric_name"] == DELIVERY
    }


def _hold_store(monkeypatch, store):
    """A second writer holds the store; the short busy wait shrinks to 1 ms so the test is fast."""
    for method in (sm.SharedMetricsStore._connection, sm.SharedMetricsStore._write):
        monkeypatch.setattr(method.__wrapped__, "__kwdefaults__", {"busy_timeout_ms": 1})
    holder = sqlite3.connect(store.database_path)
    holder.execute("BEGIN IMMEDIATE")
    return holder


def test_a_wedged_store_folds_counters_instead_of_dropping_them(store, clock, monkeypatch):
    """Audit probe: 1,100 increments behind a held lock used to land as 1,024."""
    holder = _hold_store(monkeypatch, store)
    for _ in range(1100):
        store.record_counter("hermes.client.active", {}, RESOURCE)
    assert len(store._deferred) <= sm._DEFERRED_WRITES_MAX
    holder.rollback()
    holder.close()
    store.drain_deferred()
    rows = store.counter_snapshot()
    assert [(r["metric_name"], r["value"]) for r in rows] == [("hermes.client.active", 1100)]


def test_unfoldable_overflow_is_counted_not_silent(store, clock, monkeypatch, caplog):
    """Stateful writes are never merged; the ones the bound drops are recorded as ``overflow``."""
    holder = _hold_store(monkeypatch, store)
    store.record_counter("hermes.client.active", {}, RESOURCE)  # gives the store a resource
    for i in range(1100):
        store.update_rollup_state(f"k{i}", lambda state: ({"n": 1}, []))
    holder.rollback()
    holder.close()
    store.drain_deferred()
    lost = 1101 - sm._DEFERRED_WRITES_MAX
    assert _delivery(store) == {("2026-12-01", "overflow"): lost}
    assert caplog.text.count("Shared-metrics store stayed busy; dropped") == lost


def test_delivery_rows_alone_never_open_a_package(store, clock):
    """No feedback loop: a day holding only delivery health packages nothing; with activity it rides along."""
    with store._write() as connection:
        store.record_delivery(connection, "sent", RESOURCE)
    clock[0] += timedelta(days=1)
    assert store.create_and_export_package() == []
    store.record_client_active(RESOURCE)
    with store._write() as connection:
        store.record_delivery(connection, "sent", RESOURCE)
    clock[0] += timedelta(days=1)
    [path] = store.create_and_export_package()
    names = sorted(m["name"] for m in json.loads(path.read_text())["metrics"])
    assert names == ["hermes.client.active", DELIVERY]
    # The held delivery-only day is pruned with local history, never packaged.
    clock[0] += timedelta(days=40)
    store.create_and_export_package_if_due()
    assert not [r for r in store.counter_snapshot() if r["period_start"] == "2026-12-01"]


def test_no_send_consent_records_no_delivery_health(store, clock):
    """Opt-in: a store without a send-consent window sends nothing and writes no health row,
    even when retention removes its never-sent package."""
    store.record_client_active(RESOURCE)
    clock[0] += timedelta(days=1)
    store.create_and_export_package_if_due()
    clock[0] += timedelta(days=40)
    store.record_client_active(RESOURCE)
    store.create_and_export_package_if_due()
    assert _delivery(store) == {}


def test_exit_drain_waits_for_a_detached_batch_to_requeue(store, monkeypatch):
    from contextlib import contextmanager

    detached, resume = threading.Event(), threading.Event()
    original = store._write

    @contextmanager
    def contended(**kwargs):
        if threading.current_thread() is writer:
            detached.set()
            assert resume.wait(5)
            raise sqlite3.OperationalError("database is locked")
        with original(**kwargs) as connection:
            yield connection

    monkeypatch.setattr(store, "_write", contended)
    writer = threading.Thread(target=store.record_counter, args=("hermes.client.active", {}, RESOURCE))
    writer.start()
    try:
        assert detached.wait(5)
        # A very short deadline must still return even when the writer cannot progress.
        sm.drain_deferring_stores(time.monotonic() + 0.01)
        assert writer.is_alive()
        timer = threading.Timer(0.05, resume.set)
        timer.start()
        sm.drain_deferring_stores(time.monotonic() + 3)
        assert [row["value"] for row in store.counter_snapshot()] == [1]
    finally:
        resume.set()
        writer.join(5)


def _overflow_total(store):
    return sum(v for (_d, e), v in _delivery(store).items() if e == "overflow")


def test_concurrent_writers_record_an_overflow_batch_once(store, clock, monkeypatch):
    """PR-review P2: the loss balance was read in the transaction but subtracted after commit, so
    a second writer taking the lock in between recorded the same loss again. Thread A is held
    right after its commit while thread B writes; the batch must be counted exactly once."""
    import threading
    from contextlib import contextmanager

    store.record_counter("hermes.client.active", {}, RESOURCE)  # gives the store a resource
    store._overflow_lost = 7
    original = store._write
    committed, b_done = threading.Event(), threading.Event()
    holder = {}

    @contextmanager
    def paused_write(*args, **kwargs):
        with original(*args, **kwargs) as connection:
            yield connection
        if threading.current_thread() is holder.get("a"):
            committed.set()
            assert b_done.wait(10)

    monkeypatch.setattr(store, "_write", paused_write)
    a = threading.Thread(target=lambda: store.record_counter("hermes.client.active", {}, RESOURCE))
    holder["a"] = a
    a.start()
    try:
        assert committed.wait(10)
        b = threading.Thread(target=lambda: store.record_counter("hermes.client.active", {}, RESOURCE))
        b.start()
        b.join(10)
    finally:
        b_done.set()
        a.join(10)
    assert _overflow_total(store) == 7
    assert store._overflow_lost == 0


def test_a_rolled_back_write_returns_its_overflow_batch(store, clock):
    """A claimed batch whose transaction rolls back is neither recorded nor lost: the next write
    that commits records it exactly once."""
    store.record_counter("hermes.client.active", {}, RESOURCE)
    store._overflow_lost = 5

    def boom(_connection):
        raise ValueError("write failed")

    with pytest.raises(ValueError):
        store._write_or_defer(boom)
    assert _overflow_total(store) == 0
    assert store._overflow_lost == 5
    store.record_counter("hermes.client.active", {}, RESOURCE)
    assert _overflow_total(store) == 5
    assert store._overflow_lost == 0
    store.record_counter("hermes.client.active", {}, RESOURCE)
    assert _overflow_total(store) == 5
