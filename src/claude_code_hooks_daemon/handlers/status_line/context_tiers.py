"""Shared context-tier classification — single source of truth.

Determines "what colour/tier is this context usage percentage in?" for a
given context window size. This logic is shared between the status line
(`ModelContextHandler`, which renders it as an icon/colour) and future
compact-trigger logic (which needs a plain "is this red?" boolean) — hence
its extraction into a standalone, dependency-free module.

Thresholds are keyed by context window size (in thousands of tokens). Larger
windows get tighter percentage thresholds because even moderate percentages
represent enormous absolute token counts.

200k thresholds (standard — Sonnet, Haiku, Opus-200k):
- Green (0-24%)
- Yellow (25-50%)
- Orange (51-75%)
- Red (76-89%)
- Critical (90-100%)

1000k thresholds (Opus-1M — tighter because 400k+ tokens is already huge):
- Green (0-14%)
- Yellow (15-29%)
- Orange (30-39%)
- Red (40-59%)
- Critical (60-100%)

Yellow is always derived as half of the orange threshold (integer division).

CRITICAL (Plan 00151) is a distinct top band ABOVE red. It exists so the
status line can shout a "compact NOW" signal and the compact supervisor can act
more aggressively (bypassing its cooldown) once context is dangerously high.
Crucially, CRITICAL is still "red or worse": ``is_red`` returns True across BOTH
the red and critical bands, because the sidecar's ``red`` flag drives the
supervisor's compact trigger and must not go False just because the percentage
climbed past the critical threshold.
"""

import enum
import threading
from collections.abc import Mapping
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

# ``used_percentage`` is whole-number rounded; the true value is taken to lie
# within this many points of it (see ``is_compact_relative``).
_PCT_ROUNDING_TOLERANCE = 1.0

# Sessions whose auto-compact window a ``CompactWindowTracker`` remembers.
_TRACKER_MAX_SESSIONS = 256

# Yellow band starts at half of orange (e.g. orange=51 -> yellow=25).
_YELLOW_DIVISOR = 2

# The compact-urgency midpoint is the integer mean of red and critical
# (e.g. red=76, critical=90 -> 83). Below it the ccy supervisor stays PATIENT
# in the red band (waits for the turn to settle before compacting); at/above it
# the supervisor compacts PROMPTLY even mid-turn (Plan 00152).
_COMPACT_URGENCY_DIVISOR = 2

# Fallback CRITICAL threshold for a TierThresholds constructed WITHOUT an
# explicit critical_pct (back-compat for callers predating Plan 00151). The
# canonical per-size defaults come from TierConfig.default(); this only guards
# bare TierThresholds(orange_pct=..., red_pct=...) construction.
_DEFAULT_CRITICAL_PCT = _CONTEXT_TIER_200K_CRITICAL_PCT


class ContextTier(enum.Enum):
    """Classification of context usage percentage into a colour tier."""

    GREEN = "green"
    YELLOW = "yellow"
    ORANGE = "orange"
    RED = "red"
    CRITICAL = "critical"


@dataclass(frozen=True)
class TierThresholds:
    """Orange, red and critical percentage thresholds for one context-size tier.

    ``critical_pct`` (Plan 00151) is the start of the CRITICAL band above red.
    It defaults so pre-existing ``TierThresholds(orange_pct=..., red_pct=...)``
    construction keeps working; callers that care pass it explicitly.
    """

    orange_pct: int
    red_pct: int
    critical_pct: int = _DEFAULT_CRITICAL_PCT


@dataclass(frozen=True)
class TierConfig:
    """Configurable per-window-size threshold pairs.

    Holds the (orange, red) percentage thresholds for the 200k and 1000k
    context-window-size tiers. Callers build this from their own config
    overrides (e.g. handler options), keeping this module free of any
    knowledge of how configuration is sourced.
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


def read_total_input_tokens(ctx_data: Mapping[str, object]) -> float | None:
    """The payload's ``total_input_tokens`` as a float, or None when absent or unusable.

    Booleans, strings and negative numbers are rejected (fail closed to the
    pre-existing behaviour, which does not use the figure).
    """
    value = ctx_data.get("total_input_tokens")
    if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
        return None
    return float(value)


def is_compact_relative(
    used_pct: float, window_size: int, total_input_tokens: float | None
) -> bool:
    """Whether ``used_pct`` is a share of an auto-compact window smaller than ``window_size``.

    Since Claude Code v2.1.336 the status line payload's ``used_percentage`` is
    ``total_input_tokens`` as a percentage of the auto-compact window, or of
    ``context_window_size`` when auto-compact is off (vendored
    ``remote-docs/code.claude.com/docs/en/statusline.md``, "used_percentage").
    That window is whatever Claude Code is using: the per-model ``auto`` setting
    (400K on current native-1M models, ``model-config.md`` "Compaction near 400K
    on a 1M model"), or a size the user set (``/autocompact``, ``--autocompact``,
    ``autoCompactWindow``, ``CLAUDE_CODE_AUTO_COMPACT_WINDOW``). The payload does
    not name it, but it can be recovered: it is ``total_input_tokens * 100 /
    used_pct``.

    ``used_percentage`` is whole-number rounded, so the true percentage is taken
    to lie within one point of the reported one. A single reading judges the
    window smaller than ``context_window_size`` only when the LARGEST denominator
    that range allows is still below it; a reading that could just as well be a
    share of the full window (auto-compact off, or low usage where one point of
    rounding is a large share) is NOT compact-relative.

    This single-reading test is NOT stable on its own. For a window near the
    model's (say 990K of 1M) the same window reads clear on some readings and
    ambiguous on others as the percentage steps, so the answer would toggle.
    ``CompactWindowTracker`` adds the memory that makes it stable.

    Args:
        used_pct: The payload's ``used_percentage`` (0-100)
        window_size: ``context_window_size`` in tokens (0 when unknown)
        total_input_tokens: The payload's ``total_input_tokens``, or None

    Returns:
        True when this reading alone shows progress to a smaller auto-compact window.
    """
    if window_size <= 0:
        return False
    interval = _denominator_interval(used_pct, total_input_tokens)
    return interval is not None and interval[1] < window_size


def _denominator_interval(
    used_pct: float, total_input_tokens: float | None
) -> tuple[float, float] | None:
    """The auto-compact window sizes consistent with one reading, as ``(low, high)``.

    The window is ``total_input_tokens * 100 / true_pct`` and the true percentage
    lies within ``_PCT_ROUNDING_TOLERANCE`` of ``used_pct`` (covers rounding to
    nearest and flooring). None when the reading cannot bound it: no tokens, or
    a percentage so low that the range reaches 0.
    """
    if total_input_tokens is None or total_input_tokens <= 0:
        return None
    lowest_true_pct = used_pct - _PCT_ROUNDING_TOLERANCE
    if lowest_true_pct <= 0:
        return None
    highest_true_pct = used_pct + _PCT_ROUNDING_TOLERANCE
    return (
        total_input_tokens * _FULL_PERCENT / highest_true_pct,
        total_input_tokens * _FULL_PERCENT / lowest_true_pct,
    )


class CompactWindowTracker:
    """Per-session memory that keeps the compact-relative decision stable.

    A reading that shows the percentage is relative to a window smaller than the
    model's is remembered as the interval of window sizes it allows. Every later
    reading whose own interval overlaps it keeps the decision, and narrows the
    remembered interval to the overlap, so rounding noise (an ambiguous reading,
    or an unusable one such as the first after ``/compact``) cannot flip it back.
    A reading that no longer fits the remembered window means the user changed
    it (``/autocompact``): the memory is dropped and the reading is judged fresh.

    Across a rising token count the decision therefore changes at most once, from
    full-window to compact-relative, whatever the window size. For a window so
    close to the model's that no reading ever shows it clearly (about 990K of
    1M, with floor rounding), the decision stays full-window, which is the
    pre-existing behaviour. Thread-safe: status-line renders are concurrent.
    """

    def __init__(self, max_sessions: int = _TRACKER_MAX_SESSIONS) -> None:
        self._max_sessions = max_sessions
        self._windows: dict[str, tuple[float, float]] = {}
        self._lock = threading.Lock()

    def is_compact_relative(
        self,
        session_id: str,
        used_pct: float,
        window_size: int,
        total_input_tokens: float | None,
    ) -> bool:
        """Whether this session's ``used_pct`` is relative to a smaller window, stably."""
        if window_size <= 0 or total_input_tokens is None:
            return False
        interval = _denominator_interval(used_pct, total_input_tokens)
        with self._lock:
            known = self._windows.get(session_id)
            if interval is None:
                return known is not None
            if known is not None:
                low = max(known[0], interval[0])
                high = min(known[1], interval[1])
                if low <= high:
                    self._windows[session_id] = (low, high)
                    return True
                del self._windows[session_id]
            if interval[1] < window_size:
                self._remember(session_id, interval)
                return True
            return False

    def _remember(self, session_id: str, interval: tuple[float, float]) -> None:
        """Store ``interval``, evicting the oldest session when over the bound."""
        self._windows[session_id] = interval
        while len(self._windows) > self._max_sessions:
            del self._windows[next(iter(self._windows))]


def tier_window_size(window_size: int, *, compact_relative: bool) -> int:
    """Return the window size whose tier thresholds judge ``used_percentage``.

    A compact-relative percentage is judged by the 200k tier (orange 51, red 76,
    critical 90, compact-urgent from 83): the thresholds meant for "approaching a
    limit". Judged by the 1M tier it would shout "COMPACT NOW" at 60% of a 400K
    window, 240K tokens. Claude Code compacts about 33K tokens before the
    window's end (about 367K of a 400K window, ``model-config.md``), i.e. at about
    92%, so the ccy supervisor still gets ``compact_urgent`` from 83% and
    ``critical`` from 90%, shortly before Claude Code's own trigger. Every other
    reading (auto-compact off, figures absent or unusable) keeps ``window_size``.

    Args:
        window_size: ``context_window_size`` in tokens (0 when unknown)
        compact_relative: The decision from ``CompactWindowTracker``

    Returns:
        The window size to pass to ``classify_context`` and friends.
    """
    return _CONTEXT_TIER_200K_SIZE if compact_relative else window_size


def format_tokens(tokens: float) -> str:
    """Render a token count compactly: ``850``, ``284K``, ``1M``, ``1.5M``."""
    if tokens >= _TOKENS_PER_MILLION:
        return f"{tokens / _TOKENS_PER_MILLION:.1f}".removesuffix(".0") + "M"
    if tokens >= _TOKENS_PER_THOUSAND:
        return f"{round(tokens / _TOKENS_PER_THOUSAND)}K"
    return str(round(tokens))


def classify_context(used_pct: float, window_size: int, cfg: TierConfig) -> ContextTier:
    """Classify a context usage percentage into a colour tier.

    Args:
        used_pct: Context usage percentage (0-100)
        window_size: Context window size in tokens (e.g. 200000, 1000000)
        cfg: Threshold configuration to classify against

    Returns:
        The matched ContextTier
    """
    thresholds = resolve_tier_thresholds(window_size, cfg)
    yellow_pct = thresholds.orange_pct // _YELLOW_DIVISOR

    if used_pct < yellow_pct:
        return ContextTier.GREEN
    if used_pct < thresholds.orange_pct:
        return ContextTier.YELLOW
    if used_pct < thresholds.red_pct:
        return ContextTier.ORANGE
    if used_pct < thresholds.critical_pct:
        return ContextTier.RED
    return ContextTier.CRITICAL


def is_red(used_pct: float, window_size: int, cfg: TierConfig) -> bool:
    """Return True if the usage percentage is RED **or worse** (critical).

    Convenience wrapper for callers (e.g. the compact-trigger supervisor) that
    only care about the red-or-above boolean. CRITICAL is deliberately included:
    it is the band ABOVE red, so a critical percentage is still "red" for the
    purpose of the sidecar's trigger flag — otherwise compaction would stop
    firing once context climbed past the critical threshold (Plan 00151).

    Args:
        used_pct: Context usage percentage (0-100)
        window_size: Context window size in tokens (e.g. 200000, 1000000)
        cfg: Threshold configuration to classify against

    Returns:
        True if classify_context(...) resolves to RED or CRITICAL
    """
    return classify_context(used_pct, window_size, cfg) in (
        ContextTier.RED,
        ContextTier.CRITICAL,
    )


def is_critical(used_pct: float, window_size: int, cfg: TierConfig) -> bool:
    """Return True if the usage percentage classifies as CRITICAL (Plan 00151).

    CRITICAL is the top band above red. The compact supervisor uses this to act
    more aggressively (bypassing its post-compact cooldown) and the status line
    uses it to render the loudest "compact NOW" signal.

    Args:
        used_pct: Context usage percentage (0-100)
        window_size: Context window size in tokens (e.g. 200000, 1000000)
        cfg: Threshold configuration to classify against

    Returns:
        True if classify_context(...) resolves to ContextTier.CRITICAL
    """
    return classify_context(used_pct, window_size, cfg) is ContextTier.CRITICAL


def compact_urgency_pct(thresholds: TierThresholds) -> int:
    """Return the compact-urgency midpoint between red and critical (Plan 00152).

    The midpoint is the integer mean of ``red_pct`` and ``critical_pct``
    (e.g. red=76, critical=90 -> 83). It splits the "red or worse" region into a
    lower PATIENT band ``[red, midpoint)`` and an upper PROMPT band
    ``[midpoint, critical)`` for the ccy supervisor's graduated compaction.

    Args:
        thresholds: The resolved per-window-size tier thresholds.

    Returns:
        The midpoint percentage (integer).
    """
    return (thresholds.red_pct + thresholds.critical_pct) // _COMPACT_URGENCY_DIVISOR


def is_compact_urgent(used_pct: float, window_size: int, cfg: TierConfig) -> bool:
    """Return True when usage is at/above the compact-urgency midpoint (Plan 00152).

    This is the signal the ccy supervisor uses to leave its PATIENT red band and
    compact PROMPTLY even while the child is streaming output. It is deliberately
    a superset of CRITICAL: any critical percentage is also compact-urgent,
    because critical always acts promptly.

    Args:
        used_pct: Context usage percentage (0-100)
        window_size: Context window size in tokens (e.g. 200000, 1000000)
        cfg: Threshold configuration to classify against

    Returns:
        True if ``used_pct`` is at or above ``compact_urgency_pct`` for the
        resolved tier.
    """
    thresholds = resolve_tier_thresholds(window_size, cfg)
    return used_pct >= compact_urgency_pct(thresholds)
