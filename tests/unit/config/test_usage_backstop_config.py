"""Tests for UsageBackstopConfig (Plan 00479 Task 6.2)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from claude_code_hooks_daemon.config.models import (
    USAGE_BACKSTOP_DEFAULT_PERCENT,
    Config,
    UsageBackstopConfig,
)


class TestUsageBackstopConfig:
    def test_default_is_95_percent_on_both_windows_and_on(self) -> None:
        config = UsageBackstopConfig()
        assert config.enabled is True
        assert USAGE_BACKSTOP_DEFAULT_PERCENT == 95
        assert config.effective_five_hour == 95
        assert config.effective_seven_day == 95

    def test_the_shared_threshold_applies_to_both_windows(self) -> None:
        config = UsageBackstopConfig.model_validate({"threshold_percent": 90})
        assert (config.effective_five_hour, config.effective_seven_day) == (90, 90)

    def test_a_window_threshold_beats_the_shared_one(self) -> None:
        config = UsageBackstopConfig.model_validate({"threshold_percent": 90, "seven_day": 98})
        assert (config.effective_five_hour, config.effective_seven_day) == (90, 98)

    @pytest.mark.parametrize("value", [0, 100, "95", True])
    def test_a_threshold_outside_one_to_ninety_nine_is_refused(self, value: object) -> None:
        with pytest.raises(ValidationError):
            UsageBackstopConfig.model_validate({"threshold_percent": value})

    def test_an_unknown_key_is_refused(self) -> None:
        with pytest.raises(ValidationError):
            UsageBackstopConfig.model_validate({"treshold": 90})

    def test_the_top_level_config_carries_the_block(self) -> None:
        assert Config().usage_backstop.enabled is True
        config = Config.model_validate({"usage_backstop": {"threshold_percent": 92}})
        assert config.usage_backstop.threshold_percent == 92
