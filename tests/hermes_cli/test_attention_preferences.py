from concurrent.futures import ThreadPoolExecutor

from hermes_cli.attention import cli, preferences
from hermes_cli.attention.sources import Item


def test_claim_once_until_set_changes(monkeypatch):
    items = [Item("memory", "New proposal", "/memory pending", "one")]
    monkeypatch.setattr(cli, "collect", lambda: items)
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(bool(s) for s in pool.map(lambda _: cli.startup(), range(4))) == 1
    assert "New proposal" in cli.render([])
    cli.render(["dismiss", "memory"])
    assert "New proposal" not in cli.render([])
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
