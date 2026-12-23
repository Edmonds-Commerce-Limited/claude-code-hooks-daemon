"""``scratch.sweep.auto_apply`` is obsolete once the sweep is the plain TTL sweep (Plan 00665 DESIGN-scratch-ttl.md).

The TTL sweep only removes what is past the limit its author declared, so there is nothing left to
turn off. A client config that still carries the key must load (failing would take every guard
down), the key is dropped, and one warning says to delete it. The automatic sweep runs either way.
"""

from __future__ import annotations

import logging

import pytest

from claude_code_hooks_daemon.config.models import ScratchSweepConfig


class TestTheObsoleteKey:
    @pytest.mark.parametrize("value", [True, False])
    def test_a_config_still_carrying_it_loads_and_warns_once(
        self, value: bool, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING):
            loaded = ScratchSweepConfig.model_validate({"auto_apply": value})

        warnings = [r.getMessage() for r in caplog.records if "auto_apply" in r.getMessage()]
        assert warnings == [
            "scratch.sweep.auto_apply is obsolete and ignored: the TTL sweep always runs; "
            "delete it from your hooks-daemon.yaml"
        ]
        assert "auto_apply" not in loaded.model_dump()

    def test_the_model_no_longer_has_the_field(self) -> None:
        assert "auto_apply" not in ScratchSweepConfig.model_fields

    def test_any_other_unknown_key_is_still_refused(self) -> None:
        with pytest.raises(ValueError):
            ScratchSweepConfig.model_validate({"auto_aply": False})
