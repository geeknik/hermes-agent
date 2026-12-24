"""Runtime identity contract for TUI gateway machine protocol fields."""

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

import hermes_cli
from tui_gateway import server
from tui_gateway.contracts.canonical import SessionInventoryFields
from tui_gateway.contracts.common import SessionLiveInfo


def test_session_info_advertises_base_version_and_release_date(monkeypatch):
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
