"""Tests for the pre-limit compaction decision (Plan 00479 Tasks 9.2, 9.4 and 9.6)."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from claude_code_hooks_daemon.config.models import (
    USAGE_COMPACTION_DEFAULT_FIVE_HOUR_PERCENT,
    USAGE_COMPACTION_DEFAULT_MIN_CONTEXT_TOKENS,
    USAGE_COMPACTION_DEFAULT_PROJECTED_MINUTES,
    USAGE_COMPACTION_DEFAULT_PROJECTION_FLOOR_PERCENT,
    USAGE_COMPACTION_DEFAULT_SEVEN_DAY_PERCENT,
    Config,
    UsageCompactionConfig,
)
from claude_code_hooks_daemon.core.usage_compaction import (
    LOOKBACK_SECONDS,
    MAX_JUMP_POINTS,
    MAX_SAMPLES_PER_KEY,
    MIN_SAMPLE_AGE_SECONDS,
    MIN_SAMPLE_SPACING_SECONDS,
    TRIGGER_PROJECTED,
    TRIGGER_THRESHOLD,
    CompactionDue,
    UsageRiseMeter,
    pre_limit_compaction_due,
    projected_minutes,
)
from claude_code_hooks_daemon.core.usage_snapshot import (
    UsageSnapshot,
    UsageWindow,
    read_recent_history,
)
from claude_code_hooks_daemon.utils.host_usage_ceiling import HostUsageCeiling

NOW = 1_000_000.0
FUTURE = int(NOW) + 3600
BIG_CONTEXT = 150_000.0
TEN_MINUTES = 600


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
    minutes: dict[str, float] | None = None,
) -> CompactionDue | None:
    return pre_limit_compaction_due(
        snapshot,
        context,
        config or UsageCompactionConfig(),
        ceiling,
        now=NOW,
        minutes_to_limit=minutes,
    )


class TestConfig:
    def test_defaults_are_on_with_per_window_thresholds_and_a_hundred_thousand_floor(self) -> None:
        config = Config().usage_compaction
        assert config.enabled is True
        assert config.threshold_percent is None
        assert config.min_context_tokens == USAGE_COMPACTION_DEFAULT_MIN_CONTEXT_TOKENS
        assert config.effective_five_hour == USAGE_COMPACTION_DEFAULT_FIVE_HOUR_PERCENT
        assert config.effective_seven_day == USAGE_COMPACTION_DEFAULT_SEVEN_DAY_PERCENT
        assert config.projected_minutes == USAGE_COMPACTION_DEFAULT_PROJECTED_MINUTES
        assert config.projection_floor_percent == USAGE_COMPACTION_DEFAULT_PROJECTION_FLOOR_PERCENT

    def test_owner_override_defaults_are_ninety_seven_and_twenty_minutes_from_eighty(self) -> None:
        config = UsageCompactionConfig()
        assert config.effective_five_hour == 97
        assert config.effective_seven_day == 97
        assert config.projected_minutes == 20
        assert config.projection_floor_percent == 80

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

    @pytest.mark.parametrize("value", [0, 100, True, "80"])
    def test_projection_floor_out_of_range_is_rejected(self, value: Any) -> None:
        with pytest.raises(ValidationError):
            UsageCompactionConfig.model_validate({"projection_floor_percent": value})

    def test_negative_projected_minutes_is_rejected(self) -> None:
        with pytest.raises(ValidationError):
            UsageCompactionConfig.model_validate({"projected_minutes": -1})

    def test_negative_floor_is_rejected(self) -> None:
        with pytest.raises(ValidationError):
            UsageCompactionConfig.model_validate({"min_context_tokens": -1})

    def test_unknown_key_is_rejected(self) -> None:
        with pytest.raises(ValidationError):
            UsageCompactionConfig.model_validate({"thresold_percent": 90})


class TestDecision:
    def test_five_hour_is_due_at_ninety_seven(self) -> None:
        assert _due(_snapshot(five=97.0)) == CompactionDue("five_hour", 97.0, FUTURE)

    def test_seven_day_is_not_due_at_ninety_but_is_at_ninety_seven(self) -> None:
        assert _due(_snapshot(seven=90.0)) is None
        assert _due(_snapshot(seven=97.0)) == CompactionDue("seven_day", 97.0, FUTURE + 1)

    def test_not_due_below_the_threshold(self) -> None:
        assert _due(_snapshot(five=96.9, seven=96.9)) is None

    def test_default_thresholds_are_the_constants(self) -> None:
        five = float(USAGE_COMPACTION_DEFAULT_FIVE_HOUR_PERCENT)
        seven = float(USAGE_COMPACTION_DEFAULT_SEVEN_DAY_PERCENT)
        assert _due(_snapshot(five=five - 0.1, seven=seven - 0.1)) is None
        assert _due(_snapshot(five=five)) is not None
        assert _due(_snapshot(seven=seven)) is not None

    def test_exact_tie_goes_to_five_hour(self) -> None:
        due = _due(_snapshot(five=98.0, seven=98.0))
        assert due == CompactionDue("five_hour", 98.0, FUTURE)

    def test_higher_window_is_reported_when_both_cross(self) -> None:
        due = _due(_snapshot(five=97.0, seven=98.0))
        assert due == CompactionDue("seven_day", 98.0, FUTURE + 1)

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
        config = UsageCompactionConfig(five_hour=99, seven_day=70)
        assert _due(_snapshot(five=90.0, seven=75.0), config=config) == CompactionDue(
            "seven_day", 75.0, FUTURE + 1
        )

    def test_spend_limit_never_counts(self) -> None:
        snapshot = UsageSnapshot(five_hour=None, seven_day=None, spend_limit=_window(99.0))
        assert _due(snapshot) is None


class TestCeilingInteraction:
    def test_ceiling_below_the_threshold_leaves_the_window_to_the_pause(self) -> None:
        ceiling = HostUsageCeiling(five_hour=75.0, seven_day=None, matched_labels=("x",))
        assert _due(_snapshot(five=98.0), ceiling=ceiling) is None

    def test_ceiling_equal_to_the_threshold_stands_down(self) -> None:
        ceiling = HostUsageCeiling(five_hour=97.0, seven_day=None, matched_labels=("x",))
        assert _due(_snapshot(five=98.0), ceiling=ceiling) is None

    def test_ceiling_above_the_threshold_is_fine(self) -> None:
        ceiling = HostUsageCeiling(five_hour=99.0, seven_day=None, matched_labels=("x",))
        assert _due(_snapshot(five=98.0), ceiling=ceiling) is not None

    def test_window_at_or_above_its_ceiling_is_paused_not_due(self) -> None:
        ceiling = HostUsageCeiling(five_hour=98.0, seven_day=None, matched_labels=("x",))
        assert _due(_snapshot(five=99.0), ceiling=ceiling) is None
        assert _due(_snapshot(five=98.0), ceiling=ceiling) is None
        assert _due(_snapshot(five=97.5), ceiling=ceiling) is not None

    def test_stand_down_is_per_window(self) -> None:
        ceiling = HostUsageCeiling(five_hour=97.0, seven_day=None, matched_labels=("x",))
        due = _due(_snapshot(five=98.0, seven=98.0), ceiling=ceiling)
        assert due is not None and due.window == "seven_day"


class TestProjectedTrigger:
    def test_projection_fires_below_the_threshold_above_the_floor(self) -> None:
        due = _due(_snapshot(five=85.0), minutes={"five_hour": 10.0})
        assert due == CompactionDue("five_hour", 85.0, FUTURE, TRIGGER_PROJECTED, 10.0)

    def test_projection_does_not_fire_below_the_floor(self) -> None:
        assert _due(_snapshot(five=79.9), minutes={"five_hour": 1.0}) is None

    def test_projection_fires_exactly_at_the_floor(self) -> None:
        floor = float(USAGE_COMPACTION_DEFAULT_PROJECTION_FLOOR_PERCENT)
        assert _due(_snapshot(five=floor), minutes={"five_hour": 1.0}) is not None

    def test_projection_needs_minutes_strictly_under_the_limit(self) -> None:
        assert _due(_snapshot(five=85.0), minutes={"five_hour": 20.0}) is None
        assert _due(_snapshot(five=85.0), minutes={"five_hour": 19.9}) is not None

    def test_projection_without_a_mapping_or_entry_is_not_due(self) -> None:
        assert _due(_snapshot(five=85.0)) is None
        assert _due(_snapshot(five=85.0), minutes={"seven_day": 1.0}) is None

    def test_projection_disabled_at_zero(self) -> None:
        config = UsageCompactionConfig(projected_minutes=0)
        assert _due(_snapshot(five=85.0), config=config, minutes={"five_hour": 0.5}) is None

    def test_threshold_wins_the_label_when_both_apply(self) -> None:
        due = _due(_snapshot(five=98.0), minutes={"five_hour": 2.0})
        assert due is not None
        assert due.minutes_to_limit is None
        assert due == CompactionDue("five_hour", 98.0, FUTURE, TRIGGER_THRESHOLD)

    def test_projection_respects_the_context_floor_and_enabled_switch(self) -> None:
        minutes = {"five_hour": 5.0}
        assert _due(_snapshot(five=85.0), context=1.0, minutes=minutes) is None
        config = UsageCompactionConfig(enabled=False)
        assert _due(_snapshot(five=85.0), config=config, minutes=minutes) is None

    def test_projection_ignores_an_expired_window(self) -> None:
        snapshot = UsageSnapshot(five_hour=_window(85.0, int(NOW)), seven_day=None)
        assert _due(snapshot, minutes={"five_hour": 5.0}) is None

    def test_projection_ceiling_at_or_below_the_floor_stands_down(self) -> None:
        ceiling = HostUsageCeiling(five_hour=80.0, seven_day=None, matched_labels=("x",))
        assert _due(_snapshot(five=85.0), ceiling=ceiling, minutes={"five_hour": 5.0}) is None

    def test_any_ceiling_owns_the_window_for_the_projection(self) -> None:
        minutes = {"five_hour": 5.0}
        for limit in (80.0, 90.0, 99.0):
            ceiling = HostUsageCeiling(five_hour=limit, seven_day=None, matched_labels=("x",))
            assert _due(_snapshot(five=85.0), ceiling=ceiling, minutes=minutes) is None
        ceiling = HostUsageCeiling(five_hour=90.0, seven_day=None, matched_labels=("x",))
        assert _due(_snapshot(five=89.0), ceiling=ceiling, minutes=minutes) is None

    def test_a_ceiling_on_one_window_leaves_the_projection_of_the_other(self) -> None:
        ceiling = HostUsageCeiling(five_hour=90.0, seven_day=None, matched_labels=("x",))
        due = _due(
            _snapshot(five=85.0, seven=85.0),
            ceiling=ceiling,
            minutes={"five_hour": 5.0, "seven_day": 5.0},
        )
        assert due is not None and due.window == "seven_day"

    def test_threshold_trigger_keeps_the_ceiling_rule_with_a_projection_present(self) -> None:
        ceiling = HostUsageCeiling(five_hour=99.0, seven_day=None, matched_labels=("x",))
        due = _due(_snapshot(five=98.0), ceiling=ceiling, minutes={"five_hour": 1.0})
        assert due is not None and due.trigger == TRIGGER_THRESHOLD

    def test_highest_percent_wins_across_triggers(self) -> None:
        due = _due(_snapshot(five=85.0, seven=98.0), minutes={"five_hour": 3.0})
        assert due is not None and due.window == "seven_day"
        assert due.trigger == TRIGGER_THRESHOLD

    def test_custom_floor_and_minutes(self) -> None:
        config = UsageCompactionConfig(projected_minutes=5, projection_floor_percent=50)
        assert _due(_snapshot(five=60.0), config=config, minutes={"five_hour": 4.0}) is not None
        assert _due(_snapshot(five=60.0), config=config, minutes={"five_hour": 6.0}) is None


class TestRiseMeter:
    @staticmethod
    def _meter() -> UsageRiseMeter:
        return UsageRiseMeter()

    def test_no_sample_gives_none(self) -> None:
        assert self._meter().minutes_to_limit("five_hour", 90.0, FUTURE, NOW) is None

    def test_only_a_too_recent_sample_gives_none(self) -> None:
        meter = self._meter()
        meter.observe("five_hour", 80.0, FUTURE, NOW - MIN_SAMPLE_AGE_SECONDS + 1)
        assert meter.minutes_to_limit("five_hour", 90.0, FUTURE, NOW) is None

    def test_rising_gives_minutes_to_one_hundred(self) -> None:
        meter = self._meter()
        meter.observe("five_hour", 80.0, FUTURE, NOW - TEN_MINUTES)
        # 10 points in 10 minutes is 1 point a minute, with 10 points left.
        assert meter.minutes_to_limit("five_hour", 90.0, FUTURE, NOW) == pytest.approx(10.0)

    def test_oldest_eligible_sample_in_the_lookback_is_used(self) -> None:
        meter = self._meter()
        meter.observe("five_hour", 60.0, FUTURE, NOW - LOOKBACK_SECONDS - 60)
        meter.observe("five_hour", 80.0, FUTURE, NOW - TEN_MINUTES)
        meter.observe("five_hour", 88.0, FUTURE, NOW - 60)
        assert meter.minutes_to_limit("five_hour", 90.0, FUTURE, NOW) == pytest.approx(10.0)

    def test_flat_or_falling_gives_none(self) -> None:
        meter = self._meter()
        meter.observe("five_hour", 90.0, FUTURE, NOW - TEN_MINUTES)
        assert meter.minutes_to_limit("five_hour", 90.0, FUTURE, NOW) is None
        assert meter.minutes_to_limit("five_hour", 85.0, FUTURE, NOW) is None

    def test_a_reset_starts_fresh(self) -> None:
        meter = self._meter()
        meter.observe("five_hour", 80.0, FUTURE, NOW - TEN_MINUTES)
        assert meter.minutes_to_limit("five_hour", 90.0, FUTURE + 18_000, NOW) is None

    def test_windows_are_separate(self) -> None:
        meter = self._meter()
        meter.observe("seven_day", 80.0, FUTURE, NOW - TEN_MINUTES)
        assert meter.minutes_to_limit("five_hour", 90.0, FUTURE, NOW) is None

    def test_samples_older_than_the_lookback_are_not_used(self) -> None:
        meter = self._meter()
        meter.observe("five_hour", 10.0, FUTURE, NOW - LOOKBACK_SECONDS - 1)
        assert meter.minutes_to_limit("five_hour", 90.0, FUTURE, NOW) is None

    def test_observing_trims_the_lookback_and_bounds_the_count(self) -> None:
        meter = self._meter()
        for i in range(MAX_SAMPLES_PER_KEY * 3):
            meter.observe("five_hour", 50.0 + i * 0.001, FUTURE, NOW - TEN_MINUTES + i * 0.01)
        assert meter.sample_count("five_hour", FUTURE) == MAX_SAMPLES_PER_KEY
        meter.observe("five_hour", 52.0, FUTURE, NOW + LOOKBACK_SECONDS * 2)
        assert meter.sample_count("five_hour", FUTURE) == 1

    def test_unchanged_readings_inside_the_spacing_are_not_stored(self) -> None:
        meter = self._meter()
        for i in range(10):
            meter.observe("five_hour", 80.0, FUTURE, NOW + i)
        assert meter.sample_count("five_hour", FUTURE) == 1

    def test_unchanged_reading_is_stored_once_the_spacing_has_passed(self) -> None:
        meter = self._meter()
        meter.observe("five_hour", 80.0, FUTURE, NOW)
        meter.observe("five_hour", 80.0, FUTURE, NOW + MIN_SAMPLE_SPACING_SECONDS)
        assert meter.sample_count("five_hour", FUTURE) == 2

    def test_a_changed_reading_is_stored_at_once(self) -> None:
        meter = self._meter()
        meter.observe("five_hour", 80.0, FUTURE, NOW)
        meter.observe("five_hour", 80.5, FUTURE, NOW + 1)
        assert meter.sample_count("five_hour", FUTURE) == 2

    def test_a_flood_of_renders_does_not_push_out_the_old_sample(self) -> None:
        meter = self._meter()
        meter.observe("five_hour", 80.0, FUTURE, NOW - TEN_MINUTES)
        # More than the sample bound of renders of one reading inside five minutes.
        for i in range(MAX_SAMPLES_PER_KEY * 2):
            meter.observe("five_hour", 90.0, FUTURE, NOW - 300 + i * 0.1)
        assert meter.minutes_to_limit("five_hour", 90.0, FUTURE, NOW) == pytest.approx(10.0)

    def test_a_fall_clears_the_key(self) -> None:
        meter = self._meter()
        meter.observe("five_hour", 90.0, FUTURE, NOW - TEN_MINUTES)
        meter.observe("five_hour", 40.0, FUTURE, NOW - 1)
        assert meter.sample_count("five_hour", FUTURE) == 1
        assert meter.minutes_to_limit("five_hour", 40.0, FUTURE, NOW) is None

    def test_a_jump_past_the_limit_clears_the_key(self) -> None:
        meter = self._meter()
        meter.observe("five_hour", 40.0, FUTURE, NOW - TEN_MINUTES)
        meter.observe("five_hour", 40.0 + MAX_JUMP_POINTS + 1, FUTURE, NOW - 1)
        assert meter.sample_count("five_hour", FUTURE) == 1
        assert meter.minutes_to_limit("five_hour", 90.0, FUTURE, NOW) is None

    def test_a_rise_of_exactly_the_jump_limit_is_kept(self) -> None:
        meter = self._meter()
        meter.observe("five_hour", 40.0, FUTURE, NOW - TEN_MINUTES)
        meter.observe("five_hour", 40.0 + MAX_JUMP_POINTS, FUTURE, NOW - 1)
        assert meter.sample_count("five_hour", FUTURE) == 2

    def test_unknown_key_has_no_samples(self) -> None:
        assert self._meter().sample_count("five_hour", FUTURE) == 0


class TestRecord:
    def test_as_dict_shape(self) -> None:
        assert CompactionDue("five_hour", 91.5, FUTURE).as_dict() == {
            "window": "five_hour",
            "used_percent": 91.5,
            "resets_at": FUTURE,
            "trigger": "threshold",
        }

    def test_projected_as_dict_carries_rounded_minutes(self) -> None:
        record = CompactionDue("five_hour", 85.0, FUTURE, TRIGGER_PROJECTED, 12.3456)
        assert record.as_dict() == {
            "window": "five_hour",
            "used_percent": 85.0,
            "resets_at": FUTURE,
            "trigger": "projected",
            "minutes_to_limit": 12.3,
        }


class TestProjectedMinutes:
    """``projected_minutes``: feed a meter from a snapshot and read each window's projection."""

    def test_observes_each_window_and_returns_the_projection(self) -> None:
        from claude_code_hooks_daemon.core.usage_compaction import (
            UsageRiseMeter,
            projected_minutes,
        )
        from claude_code_hooks_daemon.core.usage_snapshot import UsageSnapshot, UsageWindow

        now = 10_000.0
        meter = UsageRiseMeter()
        meter.observe("seven_day", 75.0, 99_999, now - 600)
        window = UsageWindow(used_percentage=85.0, resets_at=99_999, observed_at=now)
        snapshot = UsageSnapshot(five_hour=None, seven_day=window)
        assert projected_minutes(meter, snapshot, now) == {"seven_day": pytest.approx(15.0)}
        assert meter.sample_count("seven_day", 99_999) == 2


class TestSeedFromHistory:
    """Plan 00479 Task 9.6: a fresh meter starts from the usage history, once."""

    WEEKLY = FUTURE + 1

    @staticmethod
    def _line(observed_at: float, weekly: int, seven: float) -> str:
        return json.dumps(
            {
                "observed_at": observed_at,
                "weekly_resets_at": weekly,
                "seven_day": {"used_percentage": seven, "resets_at": weekly},
            }
        )

    def _history(self, tmp_path: Path, lines: list[str]) -> Path:
        history = tmp_path / "usage-history.jsonl"
        history.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return history

    def _snapshot(self, pct: float) -> UsageSnapshot:
        return UsageSnapshot(
            five_hour=None,
            seven_day=UsageWindow(pct, self.WEEKLY, NOW),
        )

    def test_a_restarted_meter_projects_from_the_history(self, tmp_path: Path) -> None:
        history = self._history(tmp_path, [self._line(NOW - TEN_MINUTES, self.WEEKLY, 80.0)])
        minutes = projected_minutes(
            UsageRiseMeter(), self._snapshot(90.0), NOW, history_file=lambda: history
        )
        assert minutes == {"seven_day": pytest.approx(10.0)}

    def test_without_a_history_file_nothing_is_seeded(self) -> None:
        assert projected_minutes(UsageRiseMeter(), self._snapshot(90.0), NOW) == {}

    def test_another_accounts_lines_are_not_used(self, tmp_path: Path) -> None:
        history = self._history(tmp_path, [self._line(NOW - TEN_MINUTES, self.WEEKLY + 99, 80.0)])
        meter = UsageRiseMeter()
        minutes = projected_minutes(meter, self._snapshot(90.0), NOW, history_file=lambda: history)
        assert minutes == {}
        assert meter.sample_count("seven_day", self.WEEKLY + 99) == 0

    def test_readings_older_than_the_lookback_are_not_used(self, tmp_path: Path) -> None:
        history = self._history(
            tmp_path, [self._line(NOW - LOOKBACK_SECONDS - 60, self.WEEKLY, 10.0)]
        )
        meter = UsageRiseMeter()
        projected_minutes(meter, self._snapshot(90.0), NOW, history_file=lambda: history)
        assert meter.sample_count("seven_day", self.WEEKLY) == 1

    def test_the_history_is_read_once_per_meter(self, tmp_path: Path) -> None:
        history = self._history(tmp_path, [self._line(NOW - TEN_MINUTES, self.WEEKLY, 80.0)])
        meter = UsageRiseMeter()
        projected_minutes(meter, self._snapshot(90.0), NOW, history_file=lambda: history)
        history.unlink()
        history.write_text(self._line(NOW - TEN_MINUTES, self.WEEKLY, 60.0) + "\n")
        projected_minutes(meter, self._snapshot(90.0), NOW + 1, history_file=lambda: history)
        assert meter.sample_count("seven_day", self.WEEKLY) == 2

    def test_a_missing_history_seeds_nothing_and_does_not_raise(self, tmp_path: Path) -> None:
        meter = UsageRiseMeter()
        minutes = projected_minutes(
            meter, self._snapshot(90.0), NOW, history_file=lambda: tmp_path / "absent.jsonl"
        )
        assert minutes == {}
        assert meter.sample_count("seven_day", self.WEEKLY) == 1

    def test_a_torn_history_seeds_nothing_and_does_not_raise(self, tmp_path: Path) -> None:
        history = self._history(tmp_path, ['{"observed_at": 1, "weekly_res'])
        meter = UsageRiseMeter()
        minutes = projected_minutes(meter, self._snapshot(90.0), NOW, history_file=lambda: history)
        assert minutes == {}

    def test_the_path_is_not_resolved_once_the_meter_is_seeded(self, tmp_path: Path) -> None:
        history = self._history(tmp_path, [self._line(NOW - TEN_MINUTES, self.WEEKLY, 80.0)])
        meter = UsageRiseMeter()
        assert not meter.seeded
        projected_minutes(meter, self._snapshot(90.0), NOW, history_file=lambda: history)
        assert meter.seeded

        def must_not_run() -> Path:
            raise AssertionError("the history path was resolved after seeding")

        projected_minutes(meter, self._snapshot(91.0), NOW + 1, history_file=must_not_run)

    def test_an_unresolved_path_leaves_the_meter_unseeded(self) -> None:
        meter = UsageRiseMeter()
        projected_minutes(meter, self._snapshot(90.0), NOW, history_file=lambda: None)
        assert not meter.seeded

    def test_no_weekly_window_leaves_the_meter_unseeded(self, tmp_path: Path) -> None:
        history = self._history(tmp_path, [self._line(NOW - TEN_MINUTES, self.WEEKLY, 80.0)])
        meter = UsageRiseMeter()
        snapshot = UsageSnapshot(five_hour=UsageWindow(50.0, FUTURE, NOW), seven_day=None)
        projected_minutes(meter, snapshot, NOW, history_file=lambda: history)
        assert not meter.seeded

    def test_seeding_never_inserts_readings_older_than_a_live_one(self, tmp_path: Path) -> None:
        history = self._history(tmp_path, [self._line(NOW - TEN_MINUTES, self.WEEKLY, 80.0)])
        meter = UsageRiseMeter()
        meter.observe("seven_day", 90.0, self.WEEKLY, NOW - 60)
        meter.seed_from_history(history, self.WEEKLY, NOW)
        # Seeding the older 80% behind the live 90% would be a fall that wipes the key.
        assert meter.sample_count("seven_day", self.WEEKLY) == 1
        assert meter.minutes_to_limit("seven_day", 95.0, self.WEEKLY, NOW) is None

    def test_an_account_switch_after_seeding_reads_nothing(self, tmp_path: Path) -> None:
        history = self._history(
            tmp_path,
            [
                self._line(NOW - TEN_MINUTES, self.WEEKLY, 80.0),
                self._line(NOW - TEN_MINUTES, self.WEEKLY + 99, 30.0),
            ],
        )
        meter = UsageRiseMeter()
        meter.seed_from_history(history, self.WEEKLY, NOW)
        meter.seed_from_history(history, self.WEEKLY + 99, NOW)
        assert meter.sample_count("seven_day", self.WEEKLY + 99) == 0

    def test_two_threads_seeding_a_fresh_meter_read_the_history_once(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        history = self._history(tmp_path, [self._line(NOW - TEN_MINUTES, self.WEEKLY, 80.0)])
        reads: list[int] = []
        real_read = read_recent_history

        def counting_read(path: Path, weekly: int, since: float) -> list[dict[str, Any]]:
            reads.append(1)
            return real_read(path, weekly, since)

        monkeypatch.setattr(
            "claude_code_hooks_daemon.core.usage_compaction.read_recent_history", counting_read
        )
        meter = UsageRiseMeter()
        barrier = threading.Barrier(2)

        def seed() -> None:
            barrier.wait()
            meter.seed_from_history(history, self.WEEKLY, NOW)

        threads = [threading.Thread(target=seed) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert len(reads) == 1
        assert meter.sample_count("seven_day", self.WEEKLY) == 1

    def test_seeded_samples_obey_the_fall_rule(self, tmp_path: Path) -> None:
        history = self._history(
            tmp_path,
            [
                self._line(NOW - TEN_MINUTES, self.WEEKLY, 80.0),
                self._line(NOW - TEN_MINUTES + 60, self.WEEKLY, 20.0),
            ],
        )
        meter = UsageRiseMeter()
        projected_minutes(meter, self._snapshot(21.0), NOW, history_file=lambda: history)
        # The fall restarted the window at the 20% reading; the 80% sample is gone.
        assert meter.minutes_to_limit("seven_day", 21.0, self.WEEKLY, NOW) == pytest.approx(
            (100.0 - 21.0) / (1.0 / 9.0)
        )

    def test_seeded_samples_obey_the_jump_rule(self, tmp_path: Path) -> None:
        history = self._history(
            tmp_path,
            [
                self._line(NOW - TEN_MINUTES, self.WEEKLY, 10.0),
                self._line(NOW - TEN_MINUTES + 60, self.WEEKLY, 10.0 + MAX_JUMP_POINTS + 1),
            ],
        )
        meter = UsageRiseMeter()
        meter.seed_from_history(history, self.WEEKLY, NOW)
        assert meter.sample_count("seven_day", self.WEEKLY) == 1


class TestContextTokens:
    def test_is_the_percentage_of_the_window_for_an_older_payload(self) -> None:
        from claude_code_hooks_daemon.core.usage_compaction import status_context_tokens

        payload = {
            "version": "2.1.90",
            "context_window": {"used_percentage": 50, "context_window_size": 200_000},
        }
        assert status_context_tokens(payload) == 100_000

    def test_a_current_payload_without_tokens_is_unknown(self) -> None:
        """Its percentage is a share of the compact window, so it cannot size the context."""
        from claude_code_hooks_daemon.core.usage_compaction import status_context_tokens

        payload = {
            "version": "2.1.400",
            "context_window": {"used_percentage": 50, "context_window_size": 200_000},
        }
        assert status_context_tokens(payload) == 0.0

    def test_prefers_the_payloads_token_count(self) -> None:
        """``used_percentage`` is progress to the compact trigger, so it cannot size the context."""
        from claude_code_hooks_daemon.core.usage_compaction import status_context_tokens

        payload = {
            "context_window": {
                "used_percentage": 71,
                "context_window_size": 1_000_000,
                "total_input_tokens": 284_000,
            }
        }
        assert status_context_tokens(payload) == 284_000

    def test_boolean_token_count_is_ignored(self) -> None:
        from claude_code_hooks_daemon.core.usage_compaction import status_context_tokens

        payload = {
            "version": "2.1.90",
            "context_window": {
                "used_percentage": 50,
                "context_window_size": 200_000,
                "total_input_tokens": True,
            },
        }
        assert status_context_tokens(payload) == 100_000

    def test_missing_figures_are_zero(self) -> None:
        from claude_code_hooks_daemon.core.usage_compaction import status_context_tokens

        assert status_context_tokens({}) == 0.0
        assert status_context_tokens({"context_window": {"used_percentage": None}}) == 0.0
