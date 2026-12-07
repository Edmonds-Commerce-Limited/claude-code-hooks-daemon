"""Shared context-tier classification — single source of truth.

Determines "what colour/tier is this context size in?" for a given context
window size. This logic is shared between the status line
(`ModelContextHandler`, which renders it as a colour) and the context sidecar
(which needs plain "is this red?" booleans for the compact supervisor) — hence
its extraction into a standalone, dependency-free module.

The context is measured in TOKENS (``core.context_tokens.read_context_tokens``),
never as a percentage, so the auto-compact setting makes no difference.
Thresholds are absolute token counts, each tier's percentage option times that
tier's window size, so the configured percentages keep their meaning at the
full window.

Thresholds are keyed by context window size. Larger windows get tighter
percentages because even moderate percentages represent enormous absolute token
counts.

200k tier (standard — Sonnet, Haiku, Opus-200k), percent of 200k = tokens:
- Green (below 25% = 50k)
- Yellow (25% = 50k)
- Orange (51% = 102k)
- Red (76% = 152k)
- Critical (90% = 180k)

1000k tier (Opus-1M — tighter because 400k+ tokens is already huge):
- Green (below 15% = 150k)
- Yellow (15% = 150k)
- Orange (30% = 300k)
- Red (40% = 400k)
- Critical (60% = 600k)

Yellow is always derived as half of the orange threshold (integer division).

CRITICAL is a distinct top band ABOVE red. It exists so the status line can
shout a "compact NOW" signal and the compact supervisor can act more
aggressively (bypassing its cooldown) once context is dangerously high.
Crucially, CRITICAL is still "red or worse": ``is_red`` returns True across BOTH
the red and critical bands, because the sidecar's ``red`` flag drives the
supervisor's compact trigger and must not go False just because the context
climbed past the critical threshold.
"""

import enum
from dataclasses import dataclass

# Context threshold tier sizes, in tokens. The tier whose size threshold is
# <= the actual context_window_size wins (checked largest-first), falling
# back to the smallest (200k) tier for unknown/zero window sizes.
_CONTEXT_TIER_200K_SIZE = 200_000
_CONTEXT_TIER_200K_ORANGE_PCT = 51
_CONTEXT_TIER_200K_RED_PCT = 76
_CONTEXT_TIER_200K_CRITICAL_PCT = 90

_CONTEXT_TIER_1000K_SIZE = 1_000_000
_CONTEXT_TIER_1000K_ORANGE_PCT = 30
_CONTEXT_TIER_1000K_RED_PCT = 40
_CONTEXT_TIER_1000K_CRITICAL_PCT = 60

_FULL_PERCENT = 100
_TOKENS_PER_THOUSAND = 1_000
_TOKENS_PER_MILLION = 1_000_000

# Yellow band starts at half of orange (e.g. orange=51 -> yellow=25).
_YELLOW_DIVISOR = 2

# The compact-urgency midpoint is the integer mean of red and critical
# (e.g. red=76, critical=90 -> 83). Below it the ccy supervisor stays PATIENT
# in the red band (waits for the turn to settle before compacting); at/above it
# the supervisor compacts PROMPTLY even mid-turn.
_COMPACT_URGENCY_DIVISOR = 2

# Fallback CRITICAL threshold for a TierThresholds constructed WITHOUT an
# explicit critical_pct. The canonical per-size defaults come from
# TierConfig.default(); this only guards bare
# TierThresholds(orange_pct=..., red_pct=...) construction.
_DEFAULT_CRITICAL_PCT = _CONTEXT_TIER_200K_CRITICAL_PCT


class ContextTier(enum.Enum):
    """Classification of a context token count into a colour tier."""

    GREEN = "green"
    YELLOW = "yellow"
    ORANGE = "orange"
    RED = "red"
    CRITICAL = "critical"


@dataclass(frozen=True)
class TierThresholds:
    """Orange, red and critical thresholds for one context-size tier.

    The values are percentages of the tier's window size (200k or 1M); the
    classifiers turn them into token counts. ``critical_pct`` is the start of
    the CRITICAL band above red.
    """

    orange_pct: int
    red_pct: int
    critical_pct: int = _DEFAULT_CRITICAL_PCT


@dataclass(frozen=True)
class TierConfig:
    """Configurable per-window-size threshold sets.

    Holds the thresholds for the 200k and 1000k context-window-size tiers.
    Callers build this from their own config overrides (e.g. handler options),
    keeping this module free of any knowledge of how configuration is sourced.
    """

    t200k: TierThresholds
    t1000k: TierThresholds

    @classmethod
    def default(cls) -> "TierConfig":
        """Build a TierConfig using the canonical default thresholds."""
        return cls(
            t200k=TierThresholds(
                orange_pct=_CONTEXT_TIER_200K_ORANGE_PCT,
                red_pct=_CONTEXT_TIER_200K_RED_PCT,
                critical_pct=_CONTEXT_TIER_200K_CRITICAL_PCT,
            ),
            t1000k=TierThresholds(
                orange_pct=_CONTEXT_TIER_1000K_ORANGE_PCT,
                red_pct=_CONTEXT_TIER_1000K_RED_PCT,
                critical_pct=_CONTEXT_TIER_1000K_CRITICAL_PCT,
            ),
        )


def _tier_size(window_size: int) -> int:
    """The nominal size (200k or 1M) of the tier a window size selects."""
    if window_size >= _CONTEXT_TIER_1000K_SIZE:
        return _CONTEXT_TIER_1000K_SIZE
    return _CONTEXT_TIER_200K_SIZE


def resolve_tier_thresholds(window_size: int, cfg: TierConfig) -> TierThresholds:
    """Pick the context threshold tier for the given window size.

    Tiers are checked largest-first. If the window size meets or exceeds a
    tier's size threshold, that tier's thresholds are used. Falls back to
    the smallest tier (200k) when window_size is unknown or smaller than
    all configured tiers.

    Args:
        window_size: Context window size in tokens
        cfg: Threshold configuration to resolve against

    Returns:
        The matched tier's TierThresholds
    """
    if window_size >= _CONTEXT_TIER_1000K_SIZE:
        return cfg.t1000k

    return cfg.t200k


def _pct_to_tokens(pct: int, window_size: int) -> int:
    """A tier percentage as an absolute token count of that tier's window."""
    return pct * _tier_size(window_size) // _FULL_PERCENT


def format_tokens(tokens: float) -> str:
    """Render a token count compactly: ``850``, ``284K``, ``1M``, ``1.5M``."""
    if tokens >= _TOKENS_PER_MILLION:
        return f"{tokens / _TOKENS_PER_MILLION:.1f}".removesuffix(".0") + "M"
    if tokens >= _TOKENS_PER_THOUSAND:
        return f"{round(tokens / _TOKENS_PER_THOUSAND)}K"
    return str(round(tokens))


def classify_context(tokens: float, window_size: int, cfg: TierConfig) -> ContextTier:
    """Classify a context token count into a colour tier.

    Args:
        tokens: Tokens the context holds
        window_size: Context window size in tokens (selects the tier)
        cfg: Threshold configuration to classify against

    Returns:
        The matched ContextTier
    """
    thresholds = resolve_tier_thresholds(window_size, cfg)
    yellow = _pct_to_tokens(thresholds.orange_pct // _YELLOW_DIVISOR, window_size)

    if tokens < yellow:
        return ContextTier.GREEN
    if tokens < _pct_to_tokens(thresholds.orange_pct, window_size):
        return ContextTier.YELLOW
    if tokens < _pct_to_tokens(thresholds.red_pct, window_size):
        return ContextTier.ORANGE
    if tokens < _pct_to_tokens(thresholds.critical_pct, window_size):
        return ContextTier.RED
    return ContextTier.CRITICAL


def is_red(tokens: float, window_size: int, cfg: TierConfig) -> bool:
    """Return True if the context is RED **or worse** (critical).

    CRITICAL is deliberately included: it is the band ABOVE red, so a critical
    context is still "red" for the sidecar's trigger flag — otherwise compaction
    would stop firing once context climbed past the critical threshold.
    """
    return classify_context(tokens, window_size, cfg) in (
        ContextTier.RED,
        ContextTier.CRITICAL,
    )


def is_critical(tokens: float, window_size: int, cfg: TierConfig) -> bool:
    """Return True if the context classifies as CRITICAL, the top band above red."""
    return classify_context(tokens, window_size, cfg) is ContextTier.CRITICAL


def compact_urgency_pct(thresholds: TierThresholds) -> int:
    """Return the compact-urgency midpoint between red and critical, as a percentage.

    The midpoint is the integer mean of ``red_pct`` and ``critical_pct``
    (e.g. red=76, critical=90 -> 83). It splits the "red or worse" region into a
    lower PATIENT band ``[red, midpoint)`` and an upper PROMPT band
    ``[midpoint, critical)`` for the ccy supervisor's graduated compaction.
    """
    return (thresholds.red_pct + thresholds.critical_pct) // _COMPACT_URGENCY_DIVISOR


def is_compact_urgent(tokens: float, window_size: int, cfg: TierConfig) -> bool:
    """Return True when the context is at/above the compact-urgency midpoint.

    This is the signal the ccy supervisor uses to leave its PATIENT red band and
    compact PROMPTLY even while the child is streaming output. It is deliberately
    a superset of CRITICAL: any critical context is also compact-urgent,
    because critical always acts promptly.
    """
    thresholds = resolve_tier_thresholds(window_size, cfg)
    return tokens >= _pct_to_tokens(compact_urgency_pct(thresholds), window_size)
