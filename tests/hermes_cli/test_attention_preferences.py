from concurrent.futures import ThreadPoolExecutor

from hermes_cli.attention import cli, preferences
from hermes_cli.attention.sources import Item


def test_weekly_cadence_and_invalid_plugin_output(monkeypatch):
    from hermes_cli import lifecycle
    from hermes_cli.attention.sources import _extensions

    row = {"id": "report", "message": "One turn", "command": "hermes inspect", "weekly": True}
    monkeypatch.setattr(lifecycle, "invoke_hook", lambda name: [
        [dict(row, command="hermes inspect; exit"), dict(row, message="bad\ncontrol"), row, row]
    ])
    monkeypatch.setattr(cli, "collect", lambda: list(_extensions()))
    now = preferences.time.time()
    monkeypatch.setattr(preferences.time, "time", lambda: now)
    assert "One turn" in cli.startup()
    row["message"] = "Two turns"
    assert not cli.startup()
    assert cli.render(["weekly"]).count("Two turns") == 1
    now += 7 * 86400
    assert "Two turns" in cli.startup()


def test_claim_once_until_set_changes(monkeypatch):
    items = [Item("memory", "New proposal", "/memory pending", "one")]
    monkeypatch.setattr(cli, "collect", lambda: items)
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(bool(s) for s in pool.map(lambda _: cli.startup(), range(4))) == 1
    assert "New proposal" in cli.render([])
    assert "/attention dismiss ID" in cli.render([])
    cli.render(["dismiss", "memory"])
    assert "New proposal" not in cli.render([])
    assert "/attention all" in cli.render([])
    assert "New proposal" in cli.render(["all"])
    items[0] = Item("memory", "New proposal", "/memory pending", "two")
    assert "/attention" in cli.startup()
    items.clear()
    assert not cli.startup()
    items.append(Item("memory", "New proposal", "/memory pending", "two"))
    assert cli.startup()


def test_snooze_expiry_and_ignore(monkeypatch):
    items = [Item("unmanaged", "Review skills", "hermes curator list-unmanaged")]
    monkeypatch.setattr(cli, "collect", lambda: items)
    now = preferences.time.time()
    monkeypatch.setattr(preferences.time, "time", lambda: now)
    cli.render(["snooze", "unmanaged"])
    assert not cli.startup()
    now += 7 * 86400
    assert cli.startup()
    cli.render(["ignore", "unmanaged"])
    items[0] = Item("unmanaged", "More skills", "hermes curator list-unmanaged")
    assert not cli.startup()
    cli.render(["restore", "unmanaged"])
    assert cli.startup()
