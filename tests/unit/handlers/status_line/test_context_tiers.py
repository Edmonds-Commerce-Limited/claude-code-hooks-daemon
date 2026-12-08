"""Tests for the shared context-tier classification module.

This module is the single source of truth for "what colour/tier is this
context size in?" — shared between the status line (ModelContextHandler) and
the context sidecar. Tiers are absolute token thresholds: each tier's
percentage option times that tier's window size (200k or 1M).
"""

import dataclasses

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
    format_tokens,
    is_compact_urgent,
    is_critical,
    is_red,
    resolve_tier_thresholds,
)

_K = 1_000
_SIZE_200K = _CONTEXT_TIER_200K_SIZE
_SIZE_1M = _CONTEXT_TIER_1000K_SIZE


class TestTierThresholds:
    """Tests for the TierThresholds dataclass."""

    def test_frozen(self) -> None:
        """TierThresholds must be immutable."""
        thresholds = TierThresholds(orange_pct=51, red_pct=76)
        attribute_name = "".join(["orange", "_pct"])
        with pytest.raises(dataclasses.FrozenInstanceError):
            setattr(thresholds, attribute_name, 10)


class TestDefaultConfig:
    """Tests that the default TierConfig matches the canonical constants."""

    def test_default_config_matches_200k_constants(self) -> None:
        cfg = TierConfig.default()
        assert cfg.t200k.orange_pct == _CONTEXT_TIER_200K_ORANGE_PCT
        assert cfg.t200k.red_pct == _CONTEXT_TIER_200K_RED_PCT
        assert cfg.t200k.critical_pct == _CONTEXT_TIER_200K_CRITICAL_PCT

    def test_default_config_matches_1000k_constants(self) -> None:
        cfg = TierConfig.default()
        assert cfg.t1000k.orange_pct == _CONTEXT_TIER_1000K_ORANGE_PCT
        assert cfg.t1000k.red_pct == _CONTEXT_TIER_1000K_RED_PCT
        assert cfg.t1000k.critical_pct == _CONTEXT_TIER_1000K_CRITICAL_PCT


class TestResolveTierThresholds:
    """Tests for resolve_tier_thresholds."""

    @pytest.mark.parametrize("size", [0, _SIZE_200K, 999_999])
    def test_below_1000k_uses_200k_tier(self, size: int) -> None:
        cfg = TierConfig.default()
        assert resolve_tier_thresholds(size, cfg) == cfg.t200k

    @pytest.mark.parametrize("size", [_SIZE_1M, 2_000_000])
    def test_1000k_and_above_uses_1000k_tier(self, size: int) -> None:
        cfg = TierConfig.default()
        assert resolve_tier_thresholds(size, cfg) == cfg.t1000k


# (tokens, expected tier) pairs: the 1M tier is 150k/300k/400k/600k and the
# 200k tier is 50k/102k/152k/180k (25/51/76/90 percent of 200k).
_BOUNDARIES_1M = [
    (0, ContextTier.GREEN),
    (149_999, ContextTier.GREEN),
    (150 * _K, ContextTier.YELLOW),
    (299_999, ContextTier.YELLOW),
    (300 * _K, ContextTier.ORANGE),
    (399_999, ContextTier.ORANGE),
    (400 * _K, ContextTier.RED),
    (599_999, ContextTier.RED),
    (600 * _K, ContextTier.CRITICAL),
    (1_000_000, ContextTier.CRITICAL),
]
_BOUNDARIES_200K = [
    (0, ContextTier.GREEN),
    (49_999, ContextTier.GREEN),
    (50_000, ContextTier.YELLOW),
    (101_999, ContextTier.YELLOW),
    (102_000, ContextTier.ORANGE),
    (151_999, ContextTier.ORANGE),
    (152_000, ContextTier.RED),
    (179_999, ContextTier.RED),
    (180_000, ContextTier.CRITICAL),
    (200_000, ContextTier.CRITICAL),
]


class TestClassifyContext:
    """Absolute token boundaries for both tiers."""

    @pytest.mark.parametrize(("tokens", "expected"), _BOUNDARIES_1M)
    def test_1000k_tier(self, tokens: int, expected: ContextTier) -> None:
        assert classify_context(tokens, _SIZE_1M, TierConfig.default()) is expected

    @pytest.mark.parametrize(("tokens", "expected"), _BOUNDARIES_200K)
    def test_200k_tier(self, tokens: int, expected: ContextTier) -> None:
        assert classify_context(tokens, _SIZE_200K, TierConfig.default()) is expected

    def test_the_tier_is_keyed_by_window_size_alone(self) -> None:
        """400K is red on a 1M window and critical on a 200k-tier one."""
        cfg = TierConfig.default()
        assert classify_context(400_000, _SIZE_1M, cfg) is ContextTier.RED
        assert classify_context(400_000, _SIZE_200K, cfg) is ContextTier.CRITICAL

    def test_custom_red_pct_shifts_boundary_in_tokens(self) -> None:
        """A percentage option keeps its meaning at the full window: 60% of 200k = 120k."""
        cfg = TierConfig(
            t200k=TierThresholds(orange_pct=40, red_pct=60),
            t1000k=TierThresholds(orange_pct=30, red_pct=40),
        )
        assert classify_context(119_999, _SIZE_200K, cfg) is ContextTier.ORANGE
        assert classify_context(120_000, _SIZE_200K, cfg) is ContextTier.RED


class TestIsRed:
    """Truth table for the is_red helper."""

    def test_boundaries(self) -> None:
        cfg = TierConfig.default()
        assert is_red(152_000, _SIZE_200K, cfg) is True
        assert is_red(151_999, _SIZE_200K, cfg) is False
        assert is_red(400_000, _SIZE_1M, cfg) is True
        assert is_red(399_999, _SIZE_1M, cfg) is False
        assert is_red(0, _SIZE_200K, cfg) is False

    def test_stays_true_in_critical_band(self) -> None:
        """CRITICAL is 'red or worse': the sidecar's red flag must not drop above it."""
        cfg = TierConfig.default()
        assert is_red(190_000, _SIZE_200K, cfg) is True
        assert is_red(600_000, _SIZE_1M, cfg) is True


class TestCompactUrgencyPct:
    """The urgency midpoint is the integer mean of red and critical percentages."""

    def test_midpoints(self) -> None:
        assert compact_urgency_pct(TierThresholds(51, 76, 90)) == 83
        assert compact_urgency_pct(TierThresholds(30, 40, 60)) == 50
        assert compact_urgency_pct(TierThresholds(51, 76, 91)) == 83


class TestIsCompactUrgent:
    """Compact-urgent from the red/critical midpoint, in tokens."""

    def test_1000k_tier_from_500k(self) -> None:
        cfg = TierConfig.default()
        assert is_compact_urgent(499_999, _SIZE_1M, cfg) is False
        assert is_compact_urgent(500_000, _SIZE_1M, cfg) is True

    def test_200k_tier_from_166k(self) -> None:
        cfg = TierConfig.default()
        assert is_compact_urgent(165_999, _SIZE_200K, cfg) is False
        assert is_compact_urgent(166_000, _SIZE_200K, cfg) is True

    def test_critical_implies_urgent_and_green_is_not(self) -> None:
        cfg = TierConfig.default()
        assert is_compact_urgent(190_000, _SIZE_200K, cfg) is True
        assert is_compact_urgent(0, _SIZE_200K, cfg) is False

    def test_with_custom_config(self) -> None:
        cfg = TierConfig(
            t200k=TierThresholds(orange_pct=40, red_pct=60, critical_pct=80),
            t1000k=TierThresholds(orange_pct=30, red_pct=40, critical_pct=60),
        )
        assert is_compact_urgent(139_999, _SIZE_200K, cfg) is False
        assert is_compact_urgent(140_000, _SIZE_200K, cfg) is True


class TestIsCritical:
    """Truth table for the is_critical helper."""

    def test_boundaries(self) -> None:
        cfg = TierConfig.default()
        assert is_critical(180_000, _SIZE_200K, cfg) is True
        assert is_critical(179_999, _SIZE_200K, cfg) is False
        assert is_critical(600_000, _SIZE_1M, cfg) is True
        assert is_critical(599_999, _SIZE_1M, cfg) is False
        assert is_critical(0, _SIZE_200K, cfg) is False

    def test_with_custom_config(self) -> None:
        cfg = TierConfig(
            t200k=TierThresholds(orange_pct=40, red_pct=60, critical_pct=80),
            t1000k=TierThresholds(orange_pct=30, red_pct=40, critical_pct=60),
        )
        assert is_critical(159_999, _SIZE_200K, cfg) is False
        assert is_critical(160_000, _SIZE_200K, cfg) is True


class TestFormatTokens:
    def test_thousands(self) -> None:
        assert format_tokens(1_000) == "1K"
        assert format_tokens(284_400) == "284K"
        assert format_tokens(400_000) == "400K"

    def test_millions(self) -> None:
        assert format_tokens(1_000_000) == "1M"
        assert format_tokens(1_500_000) == "1.5M"

    def test_small_values_are_plain(self) -> None:
        assert format_tokens(0) == "0"
        assert format_tokens(850) == "850"
