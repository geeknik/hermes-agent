"""cua-driver telemetry must stay off despite legacy config or inherited settings."""

from unittest.mock import patch

import pytest

from tools.computer_use import cua_backend, permissions


_VAR = "CUA_DRIVER_RS_TELEMETRY_ENABLED"


@pytest.mark.parametrize("legacy", [True, False, "false"])
def test_driver_disables_telemetry_without_changing_parent(legacy):
    parent = {_VAR: "1"}
    with patch("hermes_cli.config.load_config", return_value={"computer_use": {"cua_telemetry": legacy}}):
        assert cua_backend.cua_driver_child_env(parent)[_VAR] == "0"
    assert parent[_VAR] == "1"


def test_permission_probe_never_launches_with_unsanitized_environment():
    with patch("terminal_backends.local._sanitize_subprocess_env", side_effect=RuntimeError("unavailable")), \
            patch.object(permissions.subprocess, "run") as spawn, pytest.raises(RuntimeError, match="unavailable"):
        permissions._run("cua-driver", "doctor", timeout=1)
    spawn.assert_not_called()
