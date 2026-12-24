"""Runtime identity contract for TUI gateway machine protocol fields."""

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

import hermes_cli
from tui_gateway import server
from tui_gateway.contracts.canonical import SessionInventoryFields
from tui_gateway.contracts.common import SessionLiveInfo


def test_session_info_advertises_base_version_and_release_date(monkeypatch):
    monkeypatch.setattr("hermes_cli.distribution.runtime_build", lambda: None)
    monkeypatch.setattr(
        "hermes_cli.version_info.get_version_info",
        lambda: SimpleNamespace(base_version="1.2.3", derived_version="1.2.3+4.gabcdef0"),
    )
    monkeypatch.setattr(hermes_cli, "__release_date__", "2026.9.23")

    info = server._session_info(None, {})

    assert info["version"] == "1.2.3"
    assert info["release_date"] == "2026.9.23"


@pytest.mark.parametrize("model", [SessionLiveInfo, SessionInventoryFields])
def test_display_version_is_optional_text_separate_from_package_version(model):
    old = {"version": "1.2.3"}
    assert model.model_validate(old).model_dump(exclude_unset=True) == old
    branded = {**old, "display_version": "1.2.3+fork.4.gabcdef01 · geeknik Edition"}
    assert model.model_validate(branded).model_dump(exclude_unset=True) == branded
    with pytest.raises(ValidationError):
        model.model_validate({**old, "display_version": ["broken"]})


def test_fork_identity_matches_both_session_paths_and_local_diagnostics(monkeypatch, tmp_path):
    from gateway import session_local_inventory, status
    from hermes_cli import distribution, version_info

    commit = "a" * 40
    info = version_info.VersionInfo("1.2.3", "1.2.3+42", 42, commit, "main", "git")
    build = distribution.ForkBuild("1.2.3+fork.3.gaaaaaaaa", commit, "2026-12-23", "main", "b" * 40, 3)
    monkeypatch.setattr(distribution, "runtime_build", lambda: build)
    monkeypatch.setattr(version_info, "get_version_info", lambda: info)
    monkeypatch.setattr(session_local_inventory, "volatile_inventory", lambda cwd: {})
    canonical = session_local_inventory.session_inventory(SimpleNamespace(), None, None, str(tmp_path))
    for fields in (canonical, server._session_info(None, {})):
        assert fields["version"] == "1.2.3"
        assert fields["display_version"] == f"{build.version} · geeknik Edition"
        assert fields["release_date"] == build.date
    record = status._get_code_identity_fields()
    assert record["code_sha"] == commit and record["code_version"] == "1.2.3"
    assert record["code_display_version"] == canonical["display_version"]
