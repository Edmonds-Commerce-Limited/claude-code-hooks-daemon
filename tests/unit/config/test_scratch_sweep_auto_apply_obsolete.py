"""``scratch.sweep.auto_apply`` is gone once the sweep is the plain TTL sweep (Plan 00665 DESIGN-scratch-ttl.md).

The TTL sweep only removes what is past the limit its author declared, so there is nothing left to
turn off. A client config that still carries the key must load (failing would take every guard
down), the key is dropped, and one warning per daemon start says so. A client that set it false
is the one whose behaviour changes, so the warning says what now happens, and the migration's own
notice (see test_scratch_ttl_migration.py) carries the stamp time and the removal time.
"""

from __future__ import annotations

import logging

import pytest

from claude_code_hooks_daemon.config import models
from claude_code_hooks_daemon.config.models import ScratchSweepConfig

_TEXT = (
    "scratch.sweep.auto_apply is gone and ignored: scratch is now removed by its declared "
    "time limit, and existing scratch was stamped by the migration and goes 24 hours after "
    "it; delete the key from your hooks-daemon.yaml"
)


@pytest.fixture
def fresh_start(monkeypatch: pytest.MonkeyPatch) -> None:
    """A daemon start that has not warned yet: the once-per-process record is empty."""
    monkeypatch.setattr(models, "_OBSOLETE_KEYS_WARNED", set(), raising=False)


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if "auto_apply" in r.getMessage()]


@pytest.mark.usefixtures("fresh_start")
class TestTheObsoleteKey:
    @pytest.mark.parametrize("value", [True, False])
    def test_a_config_still_carrying_it_loads_and_says_what_now_happens(
        self, value: bool, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING):
            loaded = ScratchSweepConfig.model_validate({"auto_apply": value})

        assert _warnings(caplog) == [_TEXT]
        assert "auto_apply" not in loaded.model_dump()

    def test_a_hundred_loads_in_one_start_warn_once(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING):
            for _ in range(100):
                ScratchSweepConfig.model_validate({"auto_apply": False})

        assert _warnings(caplog) == [_TEXT]

    def test_the_model_no_longer_has_the_field(self) -> None:
        assert "auto_apply" not in ScratchSweepConfig.model_fields

    def test_any_other_unknown_key_is_still_refused(self) -> None:
        with pytest.raises(ValueError):
            ScratchSweepConfig.model_validate({"auto_aply": False})
