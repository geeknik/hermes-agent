"""Dashboard setup must launch Hermes with the selected profile as data."""

from __future__ import annotations

import shlex

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    from hermes_cli import profiles as profiles_mod
    from hermes_cli import web_server

    d = profiles_mod.get_profile_dir("demo")
    d.mkdir(parents=True, exist_ok=True)
    (d / "config.yaml").write_text("{}\n")  # identity marker: a bare dir is not a profile
    with TestClient(web_server.app, raise_server_exceptions=False) as c:
        c.headers["Authorization"] = f"Bearer {web_server._SESSION_TOKEN}"
        yield c


def test_setup_command_rejects_name_with_trailing_newline(client):
    assert client.get("/api/profiles/demo/setup-command").json() == {"command": "hermes -p demo setup"}
    resp = client.get("/api/profiles/demo%0A/setup-command")
    assert resp.status_code == 400
    assert "command" not in resp.json()
    assert "\n" not in resp.text.replace("\\n", "")


def test_open_terminal_never_spawns_a_command_with_a_newline(client, monkeypatch):
    from hermes_cli.web_routers import profiles as router_mod

    spawned = []
    monkeypatch.setattr(router_mod.subprocess, "Popen", lambda args, *a, **k: spawned.append(args))
    monkeypatch.setattr(router_mod.subprocess, "call", lambda *a, **k: 0)
    resp = client.post("/api/profiles/demo%0A/open-terminal")
    assert resp.status_code == 400
    assert spawned == []


def test_open_terminal_runs_this_install_for_the_selected_profile(client, monkeypatch):
    from hermes_cli.chat_launch import hermes_command
    from hermes_cli.web_routers import profiles as router_mod

    expected = hermes_command(["-p", "demo", "setup"])
    spawned = []
    monkeypatch.setattr(router_mod.subprocess, "Popen", lambda args, **kwargs: spawned.append(args))
    monkeypatch.setattr(router_mod.subprocess, "call", lambda *a, **k: 0)
    response = client.post("/api/profiles/demo/open-terminal")
    assert response.status_code == 200
    assert response.json() == {"ok": True, "command": "hermes -p demo setup"}
    assert len(spawned) == 1
    assert spawned[0][-len(expected):] == expected
    assert all("demo" not in arg for arg in spawned[0][:-len(expected)])


def test_terminal_argument_boundaries_survive_spaces_and_quotes():
    from hermes_cli.web_routers.profiles import _linux_terminal_commands

    argv = ["/home/Example User's Hermes/bin/hermes", "-p", "demo", "setup"]
    for terminal, command in _linux_terminal_commands(argv):
        if terminal in {"xfce4-terminal", "mate-terminal", "lxterminal"}:
            assert shlex.split(command[-1]) == argv
        else:
            assert command[-len(argv):] == argv
