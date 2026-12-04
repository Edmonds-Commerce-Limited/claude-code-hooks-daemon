"""Tests for the spawn cutoff decision near the usage limit (Plan 00479 Task 7.1)."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from claude_code_hooks_daemon.config.models import (
    USAGE_SPAWN_CUTOFF_DEFAULT_PERCENT,
    Config,
    HostConfig,
    UsageCeilingConfig,
    UsageSpawnCutoffConfig,
)
from claude_code_hooks_daemon.core.usage_snapshot import UsageSnapshot, UsageWindow
from claude_code_hooks_daemon.core.usage_spawn_cutoff import (
    SPAWN_KIND_BACKGROUND_BASH,
    SPAWN_KIND_SUBAGENT,
    SPAWN_KIND_WORKFLOW,
    SpawnCutoff,
    resolve_spawn_cutoff_config,
    spawn_cutoff_due,
    spawn_kind,
)
from claude_code_hooks_daemon.utils.host_usage_ceiling import HostUsageCeiling

NOW = 1_000_000.0
FUTURE = int(NOW) + 3600
MAX_AGE = 900.0


def _window(pct: float, *, resets_at: int = FUTURE, observed_at: float = NOW) -> UsageWindow:
    return UsageWindow(pct, resets_at, observed_at)


def _snapshot(
    five: float | None = None, seven: float | None = None, *, observed_at: float = NOW
) -> UsageSnapshot:
    return UsageSnapshot(
        five_hour=None if five is None else _window(five, observed_at=observed_at),
        seven_day=None if seven is None else _window(seven, resets_at=FUTURE + 1),
    )


def _due(
    snapshot: UsageSnapshot | None,
    config: UsageSpawnCutoffConfig | None = None,
    ceiling: HostUsageCeiling | None = None,
) -> SpawnCutoff | None:
    return spawn_cutoff_due(
        snapshot,
        config or UsageSpawnCutoffConfig(),
        ceiling,
        now=NOW,
        max_reading_age_seconds=MAX_AGE,
    )


class TestConfig:
    def test_on_by_default_at_ninety_seven_for_both_windows(self) -> None:
        config = Config().usage_spawn_cutoff
        assert config.enabled is True
        assert USAGE_SPAWN_CUTOFF_DEFAULT_PERCENT == 97
        assert config.effective_five_hour == 97
        assert config.effective_seven_day == 97

    def test_a_project_config_overrides_each_window(self) -> None:
        """A project's ``hooks-daemon.yaml`` sets each window's threshold on its own."""
        config = Config.model_validate(
            {"version": "2.0", "usage_spawn_cutoff": {"five_hour": 90, "seven_day": 99}}
        )
        resolved = resolve_spawn_cutoff_config(config, "box")
        assert (resolved.effective_five_hour, resolved.effective_seven_day) == (90, 99)

    def test_general_threshold_applies_to_both_windows_without_an_override(self) -> None:
        config = UsageSpawnCutoffConfig(threshold_percent=90)
        assert (config.effective_five_hour, config.effective_seven_day) == (90, 90)

    def test_per_window_overrides_win(self) -> None:
        config = UsageSpawnCutoffConfig(threshold_percent=90, seven_day=85)
        assert (config.effective_five_hour, config.effective_seven_day) == (90, 85)

    @pytest.mark.parametrize("value", [0, 100, -1, True, "95"])
    @pytest.mark.parametrize("field", ["threshold_percent", "five_hour", "seven_day"])
    def test_out_of_range_or_wrong_type_is_rejected(self, field: str, value: Any) -> None:
        with pytest.raises(ValidationError):
            UsageSpawnCutoffConfig.model_validate({field: value})

    def test_unknown_key_is_rejected(self) -> None:
        with pytest.raises(ValidationError):
            UsageSpawnCutoffConfig.model_validate({"threshold": 90})

    def test_a_host_entry_may_carry_its_own_block(self) -> None:
        host = HostConfig.model_validate({"usage_spawn_cutoff": {"five_hour": 80}})
        assert host.usage_spawn_cutoff is not None
        assert host.usage_spawn_cutoff.effective_five_hour == 80


class TestResolveForHost:
    def test_no_hosts_gives_the_top_level_block(self) -> None:
        config = Config(usage_spawn_cutoff=UsageSpawnCutoffConfig(five_hour=90))
        assert resolve_spawn_cutoff_config(config, "box").effective_five_hour == 90

    def test_a_matching_host_block_replaces_the_top_level_block(self) -> None:
        config = Config(
            usage_spawn_cutoff=UsageSpawnCutoffConfig(five_hour=90),
            hosts={"box": HostConfig(usage_spawn_cutoff=UsageSpawnCutoffConfig(enabled=False))},
        )
        resolved = resolve_spawn_cutoff_config(config, "box")
        assert resolved.enabled is False
        assert resolved.effective_five_hour == 97

    def test_a_host_that_does_not_match_is_ignored(self) -> None:
        config = Config(
            hosts={"other": HostConfig(usage_spawn_cutoff=UsageSpawnCutoffConfig(enabled=False))}
        )
        assert resolve_spawn_cutoff_config(config, "box").enabled is True

    def test_a_matching_host_without_a_block_is_skipped(self) -> None:
        config = Config(
            hosts={
                "first": HostConfig(
                    pattern="b*", usage_ceiling=UsageCeilingConfig(max_used_percent=98)
                ),
                "second": HostConfig(
                    pattern="bo*", usage_spawn_cutoff=UsageSpawnCutoffConfig(five_hour=80)
                ),
            }
        )
        assert resolve_spawn_cutoff_config(config, "box").effective_five_hour == 80

    def test_the_first_matching_block_in_config_order_wins(self) -> None:
        config = Config(
            hosts={
                "first": HostConfig(
                    pattern="b*", usage_spawn_cutoff=UsageSpawnCutoffConfig(five_hour=70)
                ),
                "second": HostConfig(
                    pattern="bo*", usage_spawn_cutoff=UsageSpawnCutoffConfig(five_hour=80)
                ),
            }
        )
        assert resolve_spawn_cutoff_config(config, "box").effective_five_hour == 70


class TestSpawnKind:
    @pytest.mark.parametrize("tool", ["Agent", "Task"])
    def test_a_subagent_dispatch_is_a_spawn(self, tool: str) -> None:
        assert spawn_kind(tool, {"prompt": "x"}) == SPAWN_KIND_SUBAGENT

    def test_a_workflow_is_a_spawn(self) -> None:
        assert spawn_kind("Workflow", {}) == SPAWN_KIND_WORKFLOW

    def test_a_background_bash_is_a_spawn(self) -> None:
        tool_input = {"command": "pytest", "run_in_background": True}
        assert spawn_kind("Bash", tool_input) == SPAWN_KIND_BACKGROUND_BASH

    @pytest.mark.parametrize("flag", [False, None, "true", 1])
    def test_a_foreground_bash_is_not(self, flag: Any) -> None:
        assert spawn_kind("Bash", {"command": "ls", "run_in_background": flag}) is None

    def test_a_bash_without_the_flag_is_not(self) -> None:
        assert spawn_kind("Bash", {"command": "ls"}) is None

    def test_a_bash_with_no_usable_input_is_not(self) -> None:
        assert spawn_kind("Bash", None) is None

    @pytest.mark.parametrize("tool", ["Read", "Write", "Edit", "SendMessage", "TaskStop", None, 3])
    def test_every_other_tool_is_not(self, tool: Any) -> None:
        assert spawn_kind(tool, {"run_in_background": True}) is None


class TestDecision:
    def test_five_hour_at_the_threshold_is_due(self) -> None:
        due = _due(_snapshot(five=97))
        assert due == SpawnCutoff("five_hour", 97.0, 97.0, FUTURE)

    def test_seven_day_at_the_threshold_is_due(self) -> None:
        due = _due(_snapshot(five=10, seven=98.5))
        assert due is not None
        assert (due.window, due.used_percent, due.threshold) == ("seven_day", 98.5, 97.0)

    def test_below_the_threshold_is_not_due(self) -> None:
        assert _due(_snapshot(five=96.9, seven=96.9)) is None

    def test_the_higher_window_is_reported_when_both_cross(self) -> None:
        due = _due(_snapshot(five=97.5, seven=98))
        assert due is not None
        assert due.window == "seven_day"

    def test_an_exact_tie_goes_to_five_hour(self) -> None:
        due = _due(_snapshot(five=97, seven=97))
        assert due is not None
        assert due.window == "five_hour"

    def test_disabled_is_never_due(self) -> None:
        assert _due(_snapshot(five=99), UsageSpawnCutoffConfig(enabled=False)) is None

    def test_no_snapshot_is_never_due(self) -> None:
        assert _due(None) is None

    def test_an_absent_window_is_never_due(self) -> None:
        assert _due(_snapshot()) is None

    def test_a_window_past_its_reset_is_never_due(self) -> None:
        snapshot = UsageSnapshot(five_hour=_window(99, resets_at=int(NOW)), seven_day=None)
        assert _due(snapshot) is None

    def test_a_stale_reading_is_never_due(self) -> None:
        assert _due(_snapshot(five=99, observed_at=NOW - MAX_AGE - 1)) is None

    def test_a_reading_exactly_at_the_age_limit_still_counts(self) -> None:
        assert _due(_snapshot(five=99, observed_at=NOW - MAX_AGE)) is not None

    def test_a_stale_window_does_not_hide_a_fresh_one(self) -> None:
        snapshot = UsageSnapshot(
            five_hour=_window(99, observed_at=NOW - MAX_AGE - 1),
            seven_day=_window(98, resets_at=FUTURE + 1),
        )
        due = _due(snapshot)
        assert due is not None
        assert due.window == "seven_day"

    def test_the_configured_thresholds_are_used(self) -> None:
        config = UsageSpawnCutoffConfig(five_hour=80, seven_day=99)
        assert _due(_snapshot(five=80), config) is not None
        assert _due(_snapshot(seven=98), config) is None


class TestCeilingInteraction:
    """A ceiling at or below the cutoff means the pause owns that window (as Task 9.4)."""

    def test_a_ceiling_at_the_threshold_stands_the_cutoff_down(self) -> None:
        ceiling = HostUsageCeiling(97, None, ("box",))
        assert _due(_snapshot(five=99), ceiling=ceiling) is None

    def test_a_ceiling_below_the_threshold_stands_the_cutoff_down(self) -> None:
        ceiling = HostUsageCeiling(80, None, ("box",))
        assert _due(_snapshot(five=98), ceiling=ceiling) is None

    def test_a_ceiling_above_the_threshold_leaves_the_cutoff_below_it(self) -> None:
        ceiling = HostUsageCeiling(98, None, ("box",))
        assert _due(_snapshot(five=97.5), ceiling=ceiling) is not None

    def test_the_stand_down_is_per_window(self) -> None:
        ceiling = HostUsageCeiling(80, None, ("box",))
        due = _due(_snapshot(five=99, seven=98), ceiling=ceiling)
        assert due is not None
        assert due.window == "seven_day"

    def test_a_ceiling_on_the_other_window_changes_nothing(self) -> None:
        ceiling = HostUsageCeiling(None, 80, ("box",))
        assert _due(_snapshot(five=98), ceiling=ceiling) is not None
