"""Tools can configure local counters only."""

from __future__ import annotations


from hermes_cli.tools_config import (
    _configure_shared_metrics_interactive,
    _shared_metrics_menu_label,
    _shared_metrics_state,
)


def _config(**shared):
    return {"telemetry": {"shared_metrics": shared}}


class TestState:
    def test_missing_telemetry_section_is_off(self):
        assert _shared_metrics_state({}) == (False, False)

    def test_malformed_section_does_not_raise(self):
        assert _shared_metrics_state({"telemetry": "nonsense"}) == (False, False)

class TestMenuLabel:


    def test_old_upload_setting_is_reported_as_local(self):
        label = _shared_metrics_menu_label(_config(enabled=True, send=True))
        assert "(collecting locally)" in label

    def test_retired_collect_only_answer_is_named_rather_than_read_off(self):
        label = _shared_metrics_menu_label(_config(enabled=True, send=False))
        assert "(collecting locally)" in label

    def test_off(self):
        assert "(off)" in _shared_metrics_menu_label(_config(enabled=False, send=False))


class TestToggle:
    def test_enabling_only_local_counters_persists(self, monkeypatch):
        config = _config(enabled=False)
        saved = {}
        monkeypatch.setattr(
            "hermes_cli.setup.prompt_yes_no", lambda *_a, **_k: True
        )
        monkeypatch.setattr(
            "hermes_cli.setup._record_send_consent_change", lambda **_k: None
        )
        monkeypatch.setattr(
            "hermes_cli.tools_config.save_config",
            lambda cfg: saved.update({"cfg": cfg}),
        )
        _configure_shared_metrics_interactive(config)
        assert config["telemetry"]["shared_metrics"]["enabled"] is True
        assert config["telemetry"]["shared_metrics"]["send"] is False
        assert saved, "a consent change must be written to disk"

    def test_no_write_when_nothing_changed(self, monkeypatch):
        config = _config(enabled=False, send=False)
        saved = []
        monkeypatch.setattr(
            "hermes_cli.setup.prompt_yes_no", lambda *_a, **_k: False
        )
        monkeypatch.setattr(
            "hermes_cli.tools_config.save_config", lambda cfg: saved.append(cfg)
        )
        _configure_shared_metrics_interactive(config)
        assert saved == []

    def test_disabling_collection_also_disables_sending(self, monkeypatch):
        """The toggle must not leave send=true with nothing to send."""
        config = _config(enabled=True, send=True)
        monkeypatch.setattr(
            "hermes_cli.setup.prompt_yes_no", lambda *_a, **_k: False
        )
        monkeypatch.setattr(
            "hermes_cli.tools_config.save_config", lambda cfg: None
        )
        _configure_shared_metrics_interactive(config)
        shared = config["telemetry"]["shared_metrics"]
        assert shared["enabled"] is False
        assert shared["send"] is False
