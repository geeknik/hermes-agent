"""Compatibility with old groups without enrolling any machine."""

import json
import time
from pathlib import Path

import pytest

from cron.routine_offer import routine_offer_enabled
from hermes_cli import experiments
from hermes_cli.observability import shared_metrics_contract as contract
from hermes_cli.observability import shared_metrics_experiments, shared_metrics_snapshot
from hermes_cli.observability.shared_metrics import SharedMetricsStore
from hermes_cli.observability.shared_metrics_consent import OFFER_VERSION
from hermes_cli.observability.shared_metrics_snapshot import collect_install_snapshot

SCHEMA_PATH = (
    Path(__file__).resolve().parents[2] / "hermes_cli" / "observability" / "schemas"
    / "hermes.shared_metrics.v4.schema.json"
)
RESOURCE = {"architecture": "x86_64", "hermes_version": "test", "install_method": "git", "os_family": "linux"}
TEST = "routine_offer"


@pytest.fixture
def machine(tmp_path, monkeypatch):
    """A root home and a named profile; ``answer(home, share)`` and ``bind(home)``."""
    root = tmp_path / ".hermes"
    work = root / "profiles" / "work"
    work.mkdir(parents=True)

    class Machine:
        homes = (root, work)
        groups = root / "experiments.json"
        ages: dict[Path, float] = {}

        @staticmethod
        def bind(home):
            monkeypatch.setenv("HERMES_HOME", str(home))

        @staticmethod
        def answer(home, share):
            section = {"enabled": share, "send": share, "offer_version": OFFER_VERSION}
            (home / "config.yaml").write_text(json.dumps({"telemetry": {"shared_metrics": section}}))

    monkeypatch.setattr(
        shared_metrics_snapshot, "_first_session_started_at", lambda home=None: time.time() - Machine.ages.get(home, 0))
    Machine.ages = {}
    Machine.bind(root)
    return Machine


def test_existing_local_choice_is_preserved(machine):
    machine.groups.write_text(json.dumps({TEST: "off"}))
    for home in machine.homes:
        machine.bind(home)
        assert experiments.experiment_group(TEST) == "off"


@pytest.mark.parametrize(("share", "age_days", "expected"), [
    (None, 0, None), (True, 0, None),
    (None, 2, None), (False, 0, None), (True, 2, None),
])
def test_a_machine_outside_the_test_writes_nothing(machine, share, age_days, expected):
    root, work = machine.homes
    if share is not None:
        machine.answer(root, share)
    machine.ages[work] = age_days * 86_400  # any profile's age counts
    assert experiments.experiment_group(TEST) == expected
    assert routine_offer_enabled() is False  # only a machine that drew "on" gets the offer
    assert experiments.experiment_group("no_such_test") is None
    assert not machine.groups.exists()


def test_a_damaged_file_leaves_the_test_and_is_never_redrawn(machine):
    machine.answer(machine.homes[0], True)
    machine.groups.write_text('{"routine_offer": ')
    assert experiments.experiment_group(TEST) is None
    assert machine.groups.read_text() == '{"routine_offer": '


def test_only_closed_values_reach_the_package(machine, tmp_path):
    jsonschema = pytest.importorskip("jsonschema")
    root, _ = machine.homes
    machine.answer(root, True)
    machine.groups.write_text(json.dumps({TEST: "on"}))
    inside = collect_install_snapshot({})
    older = {k: v for k, v in inside.items() if not k.startswith("experiment_")}
    store = SharedMetricsStore(tmp_path / "metrics.sqlite3", tmp_path / "outbox")
    for row in (inside, older):
        store.record_counter(contract.INSTALL_SNAPSHOT_METRIC, row, RESOURCE)
    for event in sorted(contract.ROUTINE_OFFER_EVENTS):
        fields = shared_metrics_experiments.routine_offer_fields(event=event, surface="desktop")
        store.record_counter(contract.ROUTINE_OFFER_METRIC, fields, RESOURCE)
    [path] = store.create_and_export_package()
    package = json.loads(path.read_text())
    schema = json.loads(SCHEMA_PATH.read_text())
    jsonschema.Draft202012Validator(schema).validate(package)

    labels = [m["dimensions"].get("experiment_routine_offer", "absent") for m in package["metrics"]
              if m["name"] == contract.INSTALL_SNAPSHOT_METRIC]
    assert sorted(labels) == sorted(["absent", json.loads(machine.groups.read_text())[TEST]])
    assert shared_metrics_experiments.routine_offer_fields(event="my secret task", surface="desktop") is None
    assert shared_metrics_experiments.routine_offer_fields(event="shown", surface="/home/me")["execution_surface"] == "other"
    dimensions = schema["$defs"]["install_snapshot_counter"]["properties"]["dimensions"]
    for field, values in contract.EXPERIMENT_SNAPSHOT_DIMENSIONS.items():
        assert set(dimensions["properties"][field]["enum"]) == values and field not in dimensions["required"]
