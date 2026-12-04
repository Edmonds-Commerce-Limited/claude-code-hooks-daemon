"""Tests for the pre-limit compaction decision (Plan 00479 Tasks 9.2 and 9.4)."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from claude_code_hooks_daemon.config.models import (
    USAGE_COMPACTION_DEFAULT_FIVE_HOUR_PERCENT,
    USAGE_COMPACTION_DEFAULT_MIN_CONTEXT_TOKENS,
    USAGE_COMPACTION_DEFAULT_SEVEN_DAY_PERCENT,
    Config,
    UsageCompactionConfig,
)
from claude_code_hooks_daemon.core.usage_compaction import (
    CompactionDue,
    pre_limit_compaction_due,
)
from claude_code_hooks_daemon.core.usage_snapshot import UsageSnapshot, UsageWindow
from claude_code_hooks_daemon.utils.host_usage_ceiling import HostUsageCeiling

NOW = 1_000_000.0
FUTURE = int(NOW) + 3600
BIG_CONTEXT = 150_000.0


def _window(pct: float, resets_at: int = FUTURE) -> UsageWindow:
    return UsageWindow(pct, resets_at, NOW)


def _snapshot(five: float | None = None, seven: float | None = None) -> UsageSnapshot:
    return UsageSnapshot(
        five_hour=None if five is None else _window(five),
        seven_day=None if seven is None else _window(seven, FUTURE + 1),
    )


def _due(
    snapshot: UsageSnapshot | None,
    context: float = BIG_CONTEXT,
    config: UsageCompactionConfig | None = None,
    ceiling: HostUsageCeiling | None = None,
) -> CompactionDue | None:
    return pre_limit_compaction_due(
        snapshot, context, config or UsageCompactionConfig(), ceiling, now=NOW
    )


class TestConfig:
    def test_defaults_are_on_with_per_window_thresholds_and_a_hundred_thousand_floor(self) -> None:
        config = Config().usage_compaction
        assert config.enabled is True
        assert config.threshold_percent is None
        assert config.min_context_tokens == USAGE_COMPACTION_DEFAULT_MIN_CONTEXT_TOKENS
        assert config.effective_five_hour == USAGE_COMPACTION_DEFAULT_FIVE_HOUR_PERCENT
        assert config.effective_seven_day == USAGE_COMPACTION_DEFAULT_SEVEN_DAY_PERCENT

    def test_general_threshold_applies_to_both_windows_without_an_override(self) -> None:
        config = UsageCompactionConfig(threshold_percent=70)
        assert config.effective_five_hour == 70
        assert config.effective_seven_day == 70

    def test_per_window_overrides_win(self) -> None:
        config = UsageCompactionConfig(threshold_percent=70, five_hour=85)
        assert config.effective_five_hour == 85
        assert config.effective_seven_day == 70

    @pytest.mark.parametrize("value", [0, 100, -1, True, "90", float("nan")])
    def test_threshold_out_of_range_is_rejected(self, value: Any) -> None:
        with pytest.raises(ValidationError):
            UsageCompactionConfig.model_validate({"threshold_percent": value})

    @pytest.mark.parametrize("field", ["five_hour", "seven_day"])
    def test_override_out_of_range_is_rejected(self, field: str) -> None:
        with pytest.raises(ValidationError):
            UsageCompactionConfig.model_validate({field: 100})

    def test_negative_floor_is_rejected(self) -> None:
        with pytest.raises(ValidationError):
            UsageCompactionConfig.model_validate({"min_context_tokens": -1})

    def test_unknown_key_is_rejected(self) -> None:
        with pytest.raises(ValidationError):
            UsageCompactionConfig.model_validate({"thresold_percent": 90})


class TestDecision:
    def test_five_hour_is_due_at_eighty(self) -> None:
        assert _due(_snapshot(five=80.0)) == CompactionDue("five_hour", 80.0, FUTURE)

    def test_seven_day_is_not_due_at_eighty_five_but_is_at_ninety(self) -> None:
        assert _due(_snapshot(seven=85.0)) is None
        assert _due(_snapshot(seven=90.0)) == CompactionDue("seven_day", 90.0, FUTURE + 1)

    def test_not_due_below_the_threshold(self) -> None:
        assert _due(_snapshot(five=79.9, seven=89.9)) is None

    def test_default_thresholds_are_the_constants(self) -> None:
        five = float(USAGE_COMPACTION_DEFAULT_FIVE_HOUR_PERCENT)
        seven = float(USAGE_COMPACTION_DEFAULT_SEVEN_DAY_PERCENT)
        assert _due(_snapshot(five=five - 0.1, seven=seven - 0.1)) is None
        assert _due(_snapshot(five=five)) is not None
        assert _due(_snapshot(seven=seven)) is not None

    def test_exact_tie_goes_to_five_hour(self) -> None:
        due = _due(_snapshot(five=92.0, seven=92.0))
        assert due == CompactionDue("five_hour", 92.0, FUTURE)

    def test_higher_window_is_reported_when_both_cross(self) -> None:
        due = _due(_snapshot(five=91.0, seven=95.0))
        assert due == CompactionDue("seven_day", 95.0, FUTURE + 1)

    def test_not_due_when_disabled(self) -> None:
        assert _due(_snapshot(five=99.0), config=UsageCompactionConfig(enabled=False)) is None

    def test_not_due_below_the_context_floor(self) -> None:
        assert (
            _due(_snapshot(five=99.0), context=USAGE_COMPACTION_DEFAULT_MIN_CONTEXT_TOKENS - 1.0)
            is None
        )

    def test_due_exactly_at_the_context_floor(self) -> None:
        assert (
            _due(_snapshot(five=99.0), context=float(USAGE_COMPACTION_DEFAULT_MIN_CONTEXT_TOKENS))
            is not None
        )

    def test_no_snapshot_is_never_due(self) -> None:
        assert _due(None) is None

    def test_expired_window_is_absent(self) -> None:
        snapshot = UsageSnapshot(five_hour=_window(99.0, int(NOW)), seven_day=None)
        assert _due(snapshot) is None

    def test_per_window_override_applies(self) -> None:
        config = UsageCompactionConfig(five_hour=95, seven_day=70)
        assert _due(_snapshot(five=90.0, seven=75.0), config=config) == CompactionDue(
            "seven_day", 75.0, FUTURE + 1
        )

    def test_spend_limit_never_counts(self) -> None:
        snapshot = UsageSnapshot(five_hour=None, seven_day=None, spend_limit=_window(99.0))
        assert _due(snapshot) is None


class TestCeilingInteraction:
    def test_ceiling_below_the_threshold_leaves_the_window_to_the_pause(self) -> None:
        ceiling = HostUsageCeiling(five_hour=75.0, seven_day=None, matched_labels=("x",))
        assert _due(_snapshot(five=92.0), ceiling=ceiling) is None

    def test_ceiling_equal_to_the_threshold_stands_down(self) -> None:
        ceiling = HostUsageCeiling(five_hour=80.0, seven_day=None, matched_labels=("x",))
        assert _due(_snapshot(five=92.0), ceiling=ceiling) is None

    def test_ceiling_above_the_threshold_is_fine(self) -> None:
        ceiling = HostUsageCeiling(five_hour=95.0, seven_day=None, matched_labels=("x",))
        assert _due(_snapshot(five=92.0), ceiling=ceiling) is not None

    def test_window_at_or_above_its_ceiling_is_paused_not_due(self) -> None:
        ceiling = HostUsageCeiling(five_hour=85.0, seven_day=None, matched_labels=("x",))
        assert _due(_snapshot(five=90.0), ceiling=ceiling) is None
        assert _due(_snapshot(five=85.0), ceiling=ceiling) is None
        assert _due(_snapshot(five=84.0), ceiling=ceiling) is not None

    def test_stand_down_is_per_window(self) -> None:
        ceiling = HostUsageCeiling(five_hour=80.0, seven_day=None, matched_labels=("x",))
        due = _due(_snapshot(five=92.0, seven=91.0), ceiling=ceiling)
        assert due is not None and due.window == "seven_day"


class TestRecord:
    def test_as_dict_shape(self) -> None:
        assert CompactionDue("five_hour", 91.5, FUTURE).as_dict() == {
            "window": "five_hour",
            "used_percent": 91.5,
            "resets_at": FUTURE,
        }
