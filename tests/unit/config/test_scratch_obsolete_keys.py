"""Config keys and handler names of the removed scratch machinery load, with one warning each.

A client's ``.claude/hooks-daemon.yaml`` still names them after the upgrade. Failing to load would take
every guard down, so each is accepted and dropped: a scratch config key logs ONE warning per daemon
start naming it obsolete; a removed handler name is a retired handler, which ``audit-handler-keys``
names. Plan 00665, DESIGN-scratch-ttl.md section 7.
"""

from __future__ import annotations

import logging
from typing import Any

import pytest

from claude_code_hooks_daemon.config import models
from claude_code_hooks_daemon.config.models import HandlersConfig, ScratchConfig, ScratchSweepConfig
from claude_code_hooks_daemon.constants.handlers import RETIRED_HANDLERS
from claude_code_hooks_daemon.install.handler_key_audit import audit_handler_keys

OBSOLETE_SCRATCH_KEYS: dict[str, Any] = {
    "max_ttl_hours": 48,
    "max_lifetime_hours": 200,
    "min_age_minutes": 10,
    "hold_max_ids": 100,
    "hold_max_bytes": 1024,
    "hold_pass_max_bytes": 1024,
    "background_record_max_age_hours": 12,
    "finished_quiet_seconds": 60,
    "archive": {"disposable_hours": 6},
    "keep": {"max_hours": 24},
    "filing": {"max_bytes": 1024},
    "caps": {"mode": "advise"},
}

REMOVED_HANDLER_KEYS = (
    "scratch_cap_guard",
    "scratch_keep_marker_guard",
    "scratch_inventory_refresher",
)


@pytest.fixture
def fresh_start(monkeypatch: pytest.MonkeyPatch) -> None:
    """A daemon start that has not warned yet."""
    monkeypatch.setattr(models, "_OBSOLETE_KEYS_WARNED", set(), raising=False)


def _naming(caplog: pytest.LogCaptureFixture, dotted: str) -> list[str]:
    return [r.getMessage() for r in caplog.records if dotted in r.getMessage()]


@pytest.mark.usefixtures("fresh_start")
class TestObsoleteScratchKeys:
    @pytest.mark.parametrize("key", sorted(OBSOLETE_SCRATCH_KEYS))
    def test_the_key_loads_and_is_dropped_with_one_warning(
        self, key: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING):
            loaded = ScratchConfig.model_validate({key: OBSOLETE_SCRATCH_KEYS[key]})
            ScratchConfig.model_validate({key: OBSOLETE_SCRATCH_KEYS[key]})

        said = _naming(caplog, f"scratch.{key} ")
        assert len(said) == 1
        assert "obsolete" in said[0]
        assert key not in ScratchConfig.model_fields
        assert key not in loaded.model_dump()

    def test_every_key_at_once_warns_once_each(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING):
            ScratchConfig.model_validate(dict(OBSOLETE_SCRATCH_KEYS))

        for key in OBSOLETE_SCRATCH_KEYS:
            assert len(_naming(caplog, f"scratch.{key} ")) == 1

    def test_the_sweep_max_listed_key_loads_and_is_dropped(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING):
            loaded = ScratchSweepConfig.model_validate(
                {"max_listed": 10, "unowned_entry": "advise"}
            )

        assert len(_naming(caplog, "scratch.sweep.max_listed ")) == 1
        assert "max_listed" not in loaded.model_dump()
        assert loaded.unowned_entry == "advise"

    def test_an_unknown_key_is_still_refused(self) -> None:
        with pytest.raises(ValueError):
            ScratchConfig.model_validate({"capz": {}})

    def test_the_ttl_map_and_unowned_entry_mode_survive(self) -> None:
        loaded = ScratchConfig.model_validate({"untracked_ttl": {"x": "1h"}})

        assert loaded.ttl_hours_for("x") == 1
        assert loaded.sweep.unowned_entry == "block"


class TestRemovedHandlerNames:
    @pytest.mark.parametrize("name", REMOVED_HANDLER_KEYS)
    def test_the_name_is_a_retired_handler(self, name: str) -> None:
        assert name in RETIRED_HANDLERS
        assert "scratch" in RETIRED_HANDLERS[name]

    @pytest.mark.parametrize("name", REMOVED_HANDLER_KEYS)
    def test_a_config_naming_it_loads(self, name: str) -> None:
        event = "post_tool_use" if name == "scratch_inventory_refresher" else "pre_tool_use"

        loaded = HandlersConfig.model_validate({event: {name: {"enabled": True, "priority": 19}}})

        assert getattr(loaded, event)[name]["enabled"] is True

    @pytest.mark.parametrize("name", REMOVED_HANDLER_KEYS)
    def test_the_audit_names_it_retired(self, name: str) -> None:
        event = "post_tool_use" if name == "scratch_inventory_refresher" else "pre_tool_use"

        findings = audit_handler_keys({"handlers": {event: {name: {"enabled": True}}}})

        assert [(f.key, f.kind) for f in findings] == [(name, "retired")]
