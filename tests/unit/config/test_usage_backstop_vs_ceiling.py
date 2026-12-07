"""The backstop must sit above every host ceiling: config load warns otherwise (Plan 00479 Task 6.2)."""

from __future__ import annotations

import logging

import pytest

from claude_code_hooks_daemon.config.models import Config


def _config(backstop: dict[str, object], ceiling: dict[str, object]) -> Config:
    return Config.model_validate(
        {"usage_backstop": backstop, "hosts": {"runner": {"usage_ceiling": ceiling}}}
    )


class TestBackstopAgainstTheCeiling:
    def test_a_backstop_at_or_below_a_ceiling_warns_and_loads(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING):
            config = _config({}, {"max_used_percent": 98})
        assert config.usage_backstop.effective_five_hour == 95
        assert "usage_backstop" in caplog.text
        assert "runner" in caplog.text

    def test_a_backstop_equal_to_the_ceiling_warns(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING):
            _config({}, {"five_hour": 95})
        assert "usage_backstop" in caplog.text

    def test_the_window_is_named(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING):
            _config({"seven_day": 99}, {"seven_day": 99.5})
        assert "seven_day" in caplog.text

    def test_a_ceiling_below_the_backstop_is_silent(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING):
            _config({}, {"max_used_percent": 80})
        assert "usage_backstop" not in caplog.text

    def test_a_disabled_backstop_is_silent(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING):
            _config({"enabled": False}, {"max_used_percent": 98})
        assert "usage_backstop" not in caplog.text
