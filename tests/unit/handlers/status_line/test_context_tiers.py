"""Tests for the shared context-tier classification module.

This module is the single source of truth for "what colour/tier is this
context usage percentage in?" — shared between the status line
(ModelContextHandler) and future compact-trigger logic. Boundary values here
MUST match the historical model_context.py behaviour exactly (see
test_model_context.py for the behaviour-preservation regression suite).
"""

import dataclasses
import itertools

import pytest

from claude_code_hooks_daemon.handlers.status_line.context_tiers import (
    _CONTEXT_TIER_200K_CRITICAL_PCT,
    _CONTEXT_TIER_200K_ORANGE_PCT,
    _CONTEXT_TIER_200K_RED_PCT,
    _CONTEXT_TIER_200K_SIZE,
    _CONTEXT_TIER_1000K_CRITICAL_PCT,
    _CONTEXT_TIER_1000K_ORANGE_PCT,
    _CONTEXT_TIER_1000K_RED_PCT,
    _CONTEXT_TIER_1000K_SIZE,
    ContextTier,
    TierConfig,
    TierThresholds,
    classify_context,
    compact_urgency_pct,
    is_compact_urgent,
    is_critical,
    is_red,
    resolve_tier_thresholds,
)


class TestTierThresholds:
    """Tests for the TierThresholds dataclass."""

    def test_frozen(self) -> None:
        """TierThresholds must be immutable."""
        thresholds = TierThresholds(orange_pct=51, red_pct=76)
        attribute_name = "".join(["orange", "_pct"])
        with pytest.raises(dataclasses.FrozenInstanceError):
            setattr(thresholds, attribute_name, 10)


class TestDefaultConfig:
    """Tests that the default TierConfig matches historical constants."""

    def test_default_config_matches_200k_constants(self) -> None:
        """Default 200k tier matches the canonical module constants."""
        cfg = TierConfig.default()
        assert cfg.t200k.orange_pct == _CONTEXT_TIER_200K_ORANGE_PCT
        assert cfg.t200k.red_pct == _CONTEXT_TIER_200K_RED_PCT

    def test_default_config_matches_1000k_constants(self) -> None:
        """Default 1000k tier matches the canonical module constants."""
        cfg = TierConfig.default()
        assert cfg.t1000k.orange_pct == _CONTEXT_TIER_1000K_ORANGE_PCT
        assert cfg.t1000k.red_pct == _CONTEXT_TIER_1000K_RED_PCT

    def test_default_config_matches_critical_constants(self) -> None:
        """Default tiers carry the canonical CRITICAL thresholds (Plan 00151)."""
        cfg = TierConfig.default()
        assert cfg.t200k.critical_pct == _CONTEXT_TIER_200K_CRITICAL_PCT
        assert cfg.t1000k.critical_pct == _CONTEXT_TIER_1000K_CRITICAL_PCT


class TestResolveTierThresholds:
    """Tests for resolve_tier_thresholds."""

    def test_below_1000k_uses_200k_tier(self) -> None:
        """A window size below the 1000k threshold uses the 200k tier."""
        cfg = TierConfig.default()
        result = resolve_tier_thresholds(_CONTEXT_TIER_200K_SIZE, cfg)
        assert result == cfg.t200k

    def test_zero_window_size_uses_200k_tier(self) -> None:
        """Unknown/zero window size falls back to the 200k tier."""
        cfg = TierConfig.default()
        result = resolve_tier_thresholds(0, cfg)
        assert result == cfg.t200k

    def test_exact_1000k_uses_1000k_tier(self) -> None:
        """Window size exactly at the 1000k threshold uses the 1000k tier."""
        cfg = TierConfig.default()
        result = resolve_tier_thresholds(_CONTEXT_TIER_1000K_SIZE, cfg)
        assert result == cfg.t1000k

    def test_above_1000k_uses_1000k_tier(self) -> None:
        """A hypothetical 2M window falls back to the largest (1000k) tier."""
        cfg = TierConfig.default()
        result = resolve_tier_thresholds(2_000_000, cfg)
        assert result == cfg.t1000k

    def test_custom_config_overrides_thresholds(self) -> None:
        """Custom TierConfig values are returned, not the defaults."""
        cfg = TierConfig(
            t200k=TierThresholds(orange_pct=40, red_pct=60),
            t1000k=TierThresholds(orange_pct=20, red_pct=35),
        )
        assert resolve_tier_thresholds(_CONTEXT_TIER_200K_SIZE, cfg) == cfg.t200k
        assert resolve_tier_thresholds(_CONTEXT_TIER_1000K_SIZE, cfg) == cfg.t1000k


class TestClassifyContext200k:
    """Boundary tests for the 200k tier (orange=51, red=76, yellow=25)."""

    def test_24_percent_is_green(self) -> None:
        cfg = TierConfig.default()
        assert classify_context(24.0, _CONTEXT_TIER_200K_SIZE, cfg) is ContextTier.GREEN

    def test_25_percent_is_yellow(self) -> None:
        cfg = TierConfig.default()
        assert classify_context(25.0, _CONTEXT_TIER_200K_SIZE, cfg) is ContextTier.YELLOW

    def test_50_percent_is_yellow(self) -> None:
        cfg = TierConfig.default()
        assert classify_context(50.0, _CONTEXT_TIER_200K_SIZE, cfg) is ContextTier.YELLOW

    def test_51_percent_is_orange(self) -> None:
        cfg = TierConfig.default()
        assert classify_context(51.0, _CONTEXT_TIER_200K_SIZE, cfg) is ContextTier.ORANGE

    def test_75_percent_is_orange(self) -> None:
        cfg = TierConfig.default()
        assert classify_context(75.0, _CONTEXT_TIER_200K_SIZE, cfg) is ContextTier.ORANGE

    def test_76_percent_is_red(self) -> None:
        cfg = TierConfig.default()
        assert classify_context(76.0, _CONTEXT_TIER_200K_SIZE, cfg) is ContextTier.RED

    def test_89_percent_is_red(self) -> None:
        cfg = TierConfig.default()
        assert classify_context(89.0, _CONTEXT_TIER_200K_SIZE, cfg) is ContextTier.RED

    def test_90_percent_is_critical(self) -> None:
        cfg = TierConfig.default()
        assert classify_context(90.0, _CONTEXT_TIER_200K_SIZE, cfg) is ContextTier.CRITICAL

    def test_99_percent_is_critical(self) -> None:
        cfg = TierConfig.default()
        assert classify_context(99.0, _CONTEXT_TIER_200K_SIZE, cfg) is ContextTier.CRITICAL


class TestClassifyContext1000k:
    """Boundary tests for the 1000k tier (orange=30, red=40, yellow=15)."""

    def test_14_percent_is_green(self) -> None:
        cfg = TierConfig.default()
        assert classify_context(14.0, _CONTEXT_TIER_1000K_SIZE, cfg) is ContextTier.GREEN

    def test_15_percent_is_yellow(self) -> None:
        cfg = TierConfig.default()
        assert classify_context(15.0, _CONTEXT_TIER_1000K_SIZE, cfg) is ContextTier.YELLOW

    def test_29_percent_is_yellow(self) -> None:
        cfg = TierConfig.default()
        assert classify_context(29.0, _CONTEXT_TIER_1000K_SIZE, cfg) is ContextTier.YELLOW

    def test_30_percent_is_orange(self) -> None:
        cfg = TierConfig.default()
        assert classify_context(30.0, _CONTEXT_TIER_1000K_SIZE, cfg) is ContextTier.ORANGE

    def test_39_percent_is_orange(self) -> None:
        cfg = TierConfig.default()
        assert classify_context(39.0, _CONTEXT_TIER_1000K_SIZE, cfg) is ContextTier.ORANGE

    def test_40_percent_is_red(self) -> None:
        cfg = TierConfig.default()
        assert classify_context(40.0, _CONTEXT_TIER_1000K_SIZE, cfg) is ContextTier.RED

    def test_59_percent_is_red(self) -> None:
        cfg = TierConfig.default()
        assert classify_context(59.0, _CONTEXT_TIER_1000K_SIZE, cfg) is ContextTier.RED

    def test_60_percent_is_critical(self) -> None:
        cfg = TierConfig.default()
        assert classify_context(60.0, _CONTEXT_TIER_1000K_SIZE, cfg) is ContextTier.CRITICAL


class TestClassifyContextConfigOverride:
    """Tests that classify_context honours a custom TierConfig."""

    def test_custom_red_pct_shifts_boundary(self) -> None:
        """A custom red_pct changes where RED begins."""
        cfg = TierConfig(
            t200k=TierThresholds(orange_pct=40, red_pct=60),
            t1000k=TierThresholds(
                orange_pct=_CONTEXT_TIER_1000K_ORANGE_PCT,
                red_pct=_CONTEXT_TIER_1000K_RED_PCT,
            ),
        )
        assert classify_context(59.0, _CONTEXT_TIER_200K_SIZE, cfg) is ContextTier.ORANGE
        assert classify_context(60.0, _CONTEXT_TIER_200K_SIZE, cfg) is ContextTier.RED


class TestIsRed:
    """Truth table for the is_red helper."""

    def test_is_red_true_at_200k_red_boundary(self) -> None:
        cfg = TierConfig.default()
        assert is_red(76.0, _CONTEXT_TIER_200K_SIZE, cfg) is True

    def test_is_red_false_just_below_200k_red_boundary(self) -> None:
        cfg = TierConfig.default()
        assert is_red(75.0, _CONTEXT_TIER_200K_SIZE, cfg) is False

    def test_is_red_true_at_1000k_red_boundary(self) -> None:
        cfg = TierConfig.default()
        assert is_red(40.0, _CONTEXT_TIER_1000K_SIZE, cfg) is True

    def test_is_red_false_just_below_1000k_red_boundary(self) -> None:
        cfg = TierConfig.default()
        assert is_red(39.0, _CONTEXT_TIER_1000K_SIZE, cfg) is False

    def test_is_red_false_for_green(self) -> None:
        cfg = TierConfig.default()
        assert is_red(0.0, _CONTEXT_TIER_200K_SIZE, cfg) is False

    def test_is_red_with_custom_config(self) -> None:
        """is_red respects a custom TierConfig, not just defaults."""
        cfg = TierConfig(
            t200k=TierThresholds(orange_pct=40, red_pct=60),
            t1000k=TierThresholds(
                orange_pct=_CONTEXT_TIER_1000K_ORANGE_PCT,
                red_pct=_CONTEXT_TIER_1000K_RED_PCT,
            ),
        )
        assert is_red(59.0, _CONTEXT_TIER_200K_SIZE, cfg) is False
        assert is_red(60.0, _CONTEXT_TIER_200K_SIZE, cfg) is True

    def test_is_red_stays_true_in_critical_band(self) -> None:
        """CRITICAL is 'red or worse': is_red MUST remain True at/above critical.

        The sidecar's `red` flag drives the supervisor's compact trigger, so a
        critical percentage must still read as red or compaction would silently
        stop firing above the critical threshold (Plan 00151).
        """
        cfg = TierConfig.default()
        assert is_red(90.0, _CONTEXT_TIER_200K_SIZE, cfg) is True
        assert is_red(99.0, _CONTEXT_TIER_200K_SIZE, cfg) is True
        assert is_red(60.0, _CONTEXT_TIER_1000K_SIZE, cfg) is True


class TestCompactUrgencyPct:
    """The compact-urgency midpoint sits between red and critical (Plan 00152).

    The ccy supervisor treats ``[red, midpoint)`` as the *patient* red band and
    ``[midpoint, critical)`` as the *prompt* band; the midpoint is the integer
    mean of red and critical so it is a pure function of the two thresholds.
    """

    def test_200k_midpoint_is_mean_of_red_and_critical(self) -> None:
        thresholds = TierThresholds(orange_pct=51, red_pct=76, critical_pct=90)
        assert compact_urgency_pct(thresholds) == 83

    def test_1000k_midpoint_is_mean_of_red_and_critical(self) -> None:
        thresholds = TierThresholds(orange_pct=30, red_pct=40, critical_pct=60)
        assert compact_urgency_pct(thresholds) == 50

    def test_midpoint_uses_integer_division(self) -> None:
        # red=76, critical=91 -> 167 // 2 = 83 (not 83.5).
        thresholds = TierThresholds(orange_pct=51, red_pct=76, critical_pct=91)
        assert compact_urgency_pct(thresholds) == 83


class TestIsCompactUrgent:
    """Truth table for the is_compact_urgent helper (Plan 00152)."""

    def test_below_midpoint_in_red_band_is_not_urgent(self) -> None:
        cfg = TierConfig.default()
        # 76-82% at 200k is RED but below the 83% midpoint -> patient band.
        assert is_compact_urgent(76.0, _CONTEXT_TIER_200K_SIZE, cfg) is False
        assert is_compact_urgent(82.0, _CONTEXT_TIER_200K_SIZE, cfg) is False

    def test_at_midpoint_is_urgent(self) -> None:
        cfg = TierConfig.default()
        assert is_compact_urgent(83.0, _CONTEXT_TIER_200K_SIZE, cfg) is True

    def test_upper_red_band_is_urgent(self) -> None:
        cfg = TierConfig.default()
        assert is_compact_urgent(89.0, _CONTEXT_TIER_200K_SIZE, cfg) is True

    def test_critical_implies_urgent(self) -> None:
        cfg = TierConfig.default()
        assert is_compact_urgent(90.0, _CONTEXT_TIER_200K_SIZE, cfg) is True
        assert is_compact_urgent(99.0, _CONTEXT_TIER_200K_SIZE, cfg) is True

    def test_green_is_not_urgent(self) -> None:
        cfg = TierConfig.default()
        assert is_compact_urgent(0.0, _CONTEXT_TIER_200K_SIZE, cfg) is False

    def test_1000k_midpoint_boundary(self) -> None:
        cfg = TierConfig.default()
        assert is_compact_urgent(49.0, _CONTEXT_TIER_1000K_SIZE, cfg) is False
        assert is_compact_urgent(50.0, _CONTEXT_TIER_1000K_SIZE, cfg) is True

    def test_with_custom_config(self) -> None:
        # red=60, critical=80 -> midpoint 70.
        cfg = TierConfig(
            t200k=TierThresholds(orange_pct=40, red_pct=60, critical_pct=80),
            t1000k=TierThresholds(
                orange_pct=_CONTEXT_TIER_1000K_ORANGE_PCT,
                red_pct=_CONTEXT_TIER_1000K_RED_PCT,
                critical_pct=_CONTEXT_TIER_1000K_CRITICAL_PCT,
            ),
        )
        assert is_compact_urgent(69.0, _CONTEXT_TIER_200K_SIZE, cfg) is False
        assert is_compact_urgent(70.0, _CONTEXT_TIER_200K_SIZE, cfg) is True


class TestIsCritical:
    """Truth table for the is_critical helper (Plan 00151)."""

    def test_is_critical_true_at_200k_boundary(self) -> None:
        cfg = TierConfig.default()
        assert is_critical(90.0, _CONTEXT_TIER_200K_SIZE, cfg) is True

    def test_is_critical_false_just_below_200k_boundary(self) -> None:
        cfg = TierConfig.default()
        assert is_critical(89.0, _CONTEXT_TIER_200K_SIZE, cfg) is False

    def test_is_critical_true_at_1000k_boundary(self) -> None:
        cfg = TierConfig.default()
        assert is_critical(60.0, _CONTEXT_TIER_1000K_SIZE, cfg) is True

    def test_is_critical_false_just_below_1000k_boundary(self) -> None:
        cfg = TierConfig.default()
        assert is_critical(59.0, _CONTEXT_TIER_1000K_SIZE, cfg) is False

    def test_is_critical_false_in_red_band(self) -> None:
        cfg = TierConfig.default()
        assert is_critical(80.0, _CONTEXT_TIER_200K_SIZE, cfg) is False

    def test_is_critical_false_for_green(self) -> None:
        cfg = TierConfig.default()
        assert is_critical(0.0, _CONTEXT_TIER_200K_SIZE, cfg) is False

    def test_is_critical_with_custom_config(self) -> None:
        """is_critical respects a custom critical_pct."""
        cfg = TierConfig(
            t200k=TierThresholds(orange_pct=40, red_pct=60, critical_pct=80),
            t1000k=TierThresholds(
                orange_pct=_CONTEXT_TIER_1000K_ORANGE_PCT,
                red_pct=_CONTEXT_TIER_1000K_RED_PCT,
                critical_pct=_CONTEXT_TIER_1000K_CRITICAL_PCT,
            ),
        )
        assert is_critical(79.0, _CONTEXT_TIER_200K_SIZE, cfg) is False
        assert is_critical(80.0, _CONTEXT_TIER_200K_SIZE, cfg) is True


class TestTierWindowSize:
    """``tier_window_size`` picks the tier window from the compact-relative decision."""

    def test_full_window_keeps_window_size(self) -> None:
        from claude_code_hooks_daemon.handlers.status_line.context_tiers import tier_window_size

        assert tier_window_size(1_000_000, compact_relative=False) == 1_000_000
        assert tier_window_size(0, compact_relative=False) == 0

    def test_compact_relative_uses_the_200k_tier(self) -> None:
        from claude_code_hooks_daemon.handlers.status_line.context_tiers import tier_window_size

        assert tier_window_size(1_000_000, compact_relative=True) == _CONTEXT_TIER_200K_SIZE

    def test_one_million_model_not_urgent_at_240k_tokens(self) -> None:
        """240K tokens = 60% of a 400K window: must be orange/yellow, not CRITICAL."""
        from claude_code_hooks_daemon.handlers.status_line.context_tiers import tier_window_size

        cfg = TierConfig.default()
        size = tier_window_size(1_000_000, compact_relative=True)
        assert classify_context(60.0, size, cfg) is ContextTier.ORANGE
        assert is_compact_urgent(60.0, size, cfg) is False

    def test_one_million_model_urgent_just_before_the_trigger(self) -> None:
        from claude_code_hooks_daemon.handlers.status_line.context_tiers import tier_window_size

        cfg = TierConfig.default()
        size = tier_window_size(1_000_000, compact_relative=True)
        assert is_compact_urgent(85.0, size, cfg) is True
        assert is_critical(85.0, size, cfg) is False
        assert is_critical(92.0, size, cfg) is True


def _reported(true_pct: float, mode: str) -> float:
    """``used_percentage`` as Claude Code might round it: nearest (half up) or floor."""
    return float(min(100, int(true_pct + 0.5) if mode == "nearest" else int(true_pct)))


class TestCompactWindowTrackerStability:
    """Near the full window the rounding interval is ambiguous: the decision must not toggle."""

    @staticmethod
    def _sweep(compact_window: int, mode: str, *, model_window: int = 1_000_000) -> list[bool]:
        from claude_code_hooks_daemon.handlers.status_line.context_tiers import (
            CompactWindowTracker,
        )

        tracker = CompactWindowTracker()
        decisions: list[bool] = []
        for total in range(1_000, compact_window + 1, 1_000):
            used = _reported(total * 100 / compact_window, mode)
            decisions.append(tracker.is_compact_relative("s", used, model_window, float(total)))
        return decisions

    @staticmethod
    def _transitions(decisions: list[bool]) -> tuple[int, int]:
        rises = sum(1 for a, b in itertools.pairwise(decisions) if not a and b)
        falls = sum(1 for a, b in itertools.pairwise(decisions) if a and not b)
        return rises, falls

    @pytest.mark.parametrize("mode", ["nearest", "floor"])
    @pytest.mark.parametrize("compact_window", [990_000, 900_000, 400_000, 200_000])
    def test_at_most_one_transition_per_direction(self, compact_window: int, mode: str) -> None:
        rises, falls = self._transitions(self._sweep(compact_window, mode))
        assert rises <= 1
        assert falls == 0

    @pytest.mark.parametrize("mode", ["nearest", "floor"])
    def test_default_window_ends_compact_relative(self, mode: str) -> None:
        assert self._sweep(400_000, mode)[-1] is True

    @pytest.mark.parametrize("mode", ["nearest", "floor"])
    def test_auto_compact_off_never_compact_relative(self, mode: str) -> None:
        assert not any(self._sweep(1_000_000, mode))

    def test_unusable_reading_keeps_the_remembered_decision(self) -> None:
        """Right after /compact the percentage is too low to judge: the window has not changed."""
        from claude_code_hooks_daemon.handlers.status_line.context_tiers import (
            CompactWindowTracker,
        )

        tracker = CompactWindowTracker()
        assert tracker.is_compact_relative("s", 71.0, 1_000_000, 284_000.0) is True
        assert tracker.is_compact_relative("s", 1.0, 1_000_000, 4_000.0) is True

    def test_a_changed_window_is_recognised(self) -> None:
        """/autocompact 1M mid-session: readings no longer fit the remembered window."""
        from claude_code_hooks_daemon.handlers.status_line.context_tiers import (
            CompactWindowTracker,
        )

        tracker = CompactWindowTracker()
        assert tracker.is_compact_relative("s", 71.0, 1_000_000, 284_000.0) is True
        assert tracker.is_compact_relative("s", 30.0, 1_000_000, 300_000.0) is False

    def test_sessions_are_independent(self) -> None:
        from claude_code_hooks_daemon.handlers.status_line.context_tiers import (
            CompactWindowTracker,
        )

        tracker = CompactWindowTracker()
        assert tracker.is_compact_relative("a", 71.0, 1_000_000, 284_000.0) is True
        assert tracker.is_compact_relative("b", 1.0, 1_000_000, 4_000.0) is False

    def test_absent_tokens_are_not_compact_relative(self) -> None:
        from claude_code_hooks_daemon.handlers.status_line.context_tiers import (
            CompactWindowTracker,
        )

        tracker = CompactWindowTracker()
        assert tracker.is_compact_relative("s", 71.0, 1_000_000, None) is False

    def test_memory_is_bounded(self) -> None:
        from claude_code_hooks_daemon.handlers.status_line.context_tiers import (
            CompactWindowTracker,
        )

        tracker = CompactWindowTracker(max_sessions=2)
        for sid in ("a", "b", "c"):
            tracker.is_compact_relative(sid, 71.0, 1_000_000, 284_000.0)
        # "a" was evicted, so an unusable reading no longer inherits its decision.
        assert tracker.is_compact_relative("a", 1.0, 1_000_000, 4_000.0) is False
        assert tracker.is_compact_relative("c", 1.0, 1_000_000, 4_000.0) is True

    def test_eviction_is_least_recently_used(self) -> None:
        """A session that keeps rendering survives 256-style churn from newer sessions."""
        from claude_code_hooks_daemon.handlers.status_line.context_tiers import (
            CompactWindowTracker,
        )

        tracker = CompactWindowTracker(max_sessions=2)
        tracker.is_compact_relative("a", 71.0, 1_000_000, 284_000.0)
        tracker.is_compact_relative("b", 71.0, 1_000_000, 284_000.0)
        # "a" renders again, so "b" is now the least recently used.
        tracker.is_compact_relative("a", 71.0, 1_000_000, 284_000.0)
        tracker.is_compact_relative("c", 71.0, 1_000_000, 284_000.0)
        assert tracker.is_compact_relative("a", 1.0, 1_000_000, 4_000.0) is True
        assert tracker.is_compact_relative("b", 1.0, 1_000_000, 4_000.0) is False

    def test_unusable_reading_also_refreshes_recency(self) -> None:
        from claude_code_hooks_daemon.handlers.status_line.context_tiers import (
            CompactWindowTracker,
        )

        tracker = CompactWindowTracker(max_sessions=2)
        tracker.is_compact_relative("a", 71.0, 1_000_000, 284_000.0)
        tracker.is_compact_relative("b", 71.0, 1_000_000, 284_000.0)
        tracker.is_compact_relative("a", 1.0, 1_000_000, 4_000.0)
        tracker.is_compact_relative("c", 71.0, 1_000_000, 284_000.0)
        assert tracker.is_compact_relative("a", 1.0, 1_000_000, 4_000.0) is True


class TestFreshReading:
    """A first reading tolerates whole-number rounding of ``used_percentage`` (+/- 1 point)."""

    @staticmethod
    def _decide(used: float, window: int, total: float | None) -> bool:
        from claude_code_hooks_daemon.handlers.status_line.context_tiers import (
            CompactWindowTracker,
        )

        return CompactWindowTracker().is_compact_relative("s", used, window, total)

    def test_default_auto_window_on_a_million_model(self) -> None:
        assert self._decide(71.0, 1_000_000, 284_000) is True

    def test_auto_compact_off_ratio_about_one(self) -> None:
        assert self._decide(28.0, 1_000_000, 284_000) is False
        assert self._decide(28.0, 1_000_000, 280_000) is False
        assert self._decide(28.0, 1_000_000, 289_999) is False

    def test_two_hundred_k_window_set_on_a_million_model(self) -> None:
        """CLAUDE_CODE_AUTO_COMPACT_WINDOW=200000: percentage is of 200K, ratio about 0.2."""
        assert self._decide(75.0, 1_000_000, 150_000) is True
        assert self._decide(100.0, 1_000_000, 200_000) is True

    def test_smaller_window_set_on_a_two_hundred_k_model(self) -> None:
        """/autocompact 100k on a 200K model: 60K tokens read as 60%."""
        assert self._decide(60.0, 200_000, 60_000) is True

    def test_two_hundred_k_model_percentage_of_its_window(self) -> None:
        assert self._decide(30.0, 200_000, 60_000) is False

    @pytest.mark.parametrize("total", [449_600, 449_900, 450_000, 450_400, 450_900])
    def test_nine_hundred_k_window_is_stable_across_ticks(self, total: int) -> None:
        """/autocompact 900k on 1M sits on a 0.9 ratio; no tick may flip the decision."""
        assert self._decide(50.0, 1_000_000, total) is True

    @pytest.mark.parametrize("used", [1.0, 2.0, 3.0, 4.0])
    def test_rounding_at_low_usage_never_flickers(self, used: float) -> None:
        """35K of 1M with auto-compact off reads 3% or 4%: ambiguous, so never compact-relative."""
        assert self._decide(used, 1_000_000, 35_000) is False

    def test_missing_or_unusable_figures_are_not_compact_relative(self) -> None:
        assert self._decide(60.0, 1_000_000, None) is False
        assert self._decide(60.0, 1_000_000, 0) is False
        assert self._decide(0.0, 1_000_000, 100) is False
        assert self._decide(60.0, 0, 240_000) is False


class TestReadTotalInputTokens:
    def test_reads_numbers(self) -> None:
        from claude_code_hooks_daemon.handlers.status_line.context_tiers import (
            read_total_input_tokens,
        )

        assert read_total_input_tokens({"total_input_tokens": 5}) == 5.0
        assert read_total_input_tokens({"total_input_tokens": 5.5}) == 5.5

    @pytest.mark.parametrize("value", [None, True, "5", -1, [1]])
    def test_rejects_everything_else(self, value: object) -> None:
        from claude_code_hooks_daemon.handlers.status_line.context_tiers import (
            read_total_input_tokens,
        )

        assert read_total_input_tokens({"total_input_tokens": value}) is None

    def test_missing_key(self) -> None:
        from claude_code_hooks_daemon.handlers.status_line.context_tiers import (
            read_total_input_tokens,
        )

        assert read_total_input_tokens({}) is None


class TestFormatTokens:
    def test_thousands(self) -> None:
        from claude_code_hooks_daemon.handlers.status_line.context_tiers import format_tokens

        assert format_tokens(284_000) == "284K"
        assert format_tokens(284_400) == "284K"

    def test_millions(self) -> None:
        from claude_code_hooks_daemon.handlers.status_line.context_tiers import format_tokens

        assert format_tokens(1_000_000) == "1M"
        assert format_tokens(1_500_000) == "1.5M"

    def test_small_values_are_plain(self) -> None:
        from claude_code_hooks_daemon.handlers.status_line.context_tiers import format_tokens

        assert format_tokens(850) == "850"
        assert format_tokens(0) == "0"
