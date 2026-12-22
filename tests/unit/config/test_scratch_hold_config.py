"""The ``scratch.hold_*`` settings of the hold store (GitHub #1060, slice S1)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from claude_code_hooks_daemon.config.models import ScratchConfig


class TestHoldDefaults:
    def test_hold_hours_defaults_to_a_week(self) -> None:
        assert ScratchConfig().hold_hours == 168

    def test_the_two_limits_have_defaults(self) -> None:
        config = ScratchConfig()
        assert config.hold_max_ids == 500
        assert config.hold_max_bytes == 4 * 1024**3


class TestHoldValidation:
    def test_hold_hours_can_be_set(self) -> None:
        assert ScratchConfig.model_validate({"hold_hours": 48}).hold_hours == 48

    @pytest.mark.parametrize("hours", [0, 23, -1])
    def test_hold_hours_below_a_day_is_rejected(self, hours: int) -> None:
        with pytest.raises(ValidationError, match="hold_hours"):
            ScratchConfig.model_validate({"hold_hours": hours})

    @pytest.mark.parametrize("key", ["hold_max_ids", "hold_max_bytes"])
    @pytest.mark.parametrize("value", [0, -5])
    def test_a_limit_below_one_is_rejected(self, key: str, value: int) -> None:
        with pytest.raises(ValidationError, match=key):
            ScratchConfig.model_validate({key: value})

    def test_a_non_number_hold_hours_is_rejected(self) -> None:
        with pytest.raises(ValidationError, match="hold_hours"):
            ScratchConfig.model_validate({"hold_hours": "never"})
