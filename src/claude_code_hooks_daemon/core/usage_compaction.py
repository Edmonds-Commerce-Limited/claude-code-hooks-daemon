"""Decide whether a session is due a compaction before the account limit (Plan 00479 Phase 9).

A compaction is a model call, so it is impossible once a usage window reaches its
limit. A session that hits the weekly limit with a large context stays down and
costs a full uncached re-read to resume. This module is the daemon's half of the
fix: a PURE decision that the status-line context sidecar records for the
supervisor, which alone decides when it is safe to inject ``/compact``.

Due means all of: the feature is enabled, the context is at or above the floor,
and a live subscription window is at or above its threshold. A missing or
expired reading is never due. A window whose host usage ceiling is at or below
that window's threshold, or that is already at or above its ceiling, is left to
the pause path, which compacts at the pause.
"""

from __future__ import annotations

from dataclasses import dataclass

from claude_code_hooks_daemon.config.models import UsageCompactionConfig
from claude_code_hooks_daemon.core.usage_snapshot import (
    FIVE_HOUR_KEY,
    SEVEN_DAY_KEY,
    UsageSnapshot,
    UsageWindow,
)
from claude_code_hooks_daemon.utils.host_usage_ceiling import HostUsageCeiling


@dataclass(frozen=True, slots=True)
class CompactionDue:
    """The window that crossed its pre-limit threshold.

    Attributes:
        window: ``five_hour`` or ``seven_day``.
        used_percent: The window's used percentage when it was read.
        resets_at: Epoch seconds at which the window rolls over.
    """

    window: str
    used_percent: float
    resets_at: int

    def as_dict(self) -> dict[str, str | float | int]:
        """The record as written into the context sidecar."""
        return {
            "window": self.window,
            "used_percent": self.used_percent,
            "resets_at": self.resets_at,
        }


def pre_limit_compaction_due(
    snapshot: UsageSnapshot | None,
    context_tokens: float,
    config: UsageCompactionConfig,
    ceiling: HostUsageCeiling | None = None,
    *,
    now: float,
) -> CompactionDue | None:
    """The due record, or None when no compaction is due.

    Args:
        snapshot: The live usage windows, or None when none were read.
        context_tokens: Tokens the session's context holds.
        config: The ``usage_compaction`` block.
        ceiling: The host's usage ceiling, when one applies; a window whose
            ceiling is at or below its threshold is left to the pause path.
        now: Epoch seconds, so a window past its ``resets_at`` reads as absent.

    Returns:
        The crossed window (the higher percentage when both crossed; an exact tie
        goes to ``five_hour``, the first candidate), or None. A window already at
        or above its ceiling is paused, and the pause owns that compaction.
    """
    if snapshot is None or not config.enabled or context_tokens < config.min_context_tokens:
        return None
    candidates: tuple[tuple[str, UsageWindow | None, float, float | None], ...] = (
        (
            FIVE_HOUR_KEY,
            snapshot.five_hour,
            config.effective_five_hour,
            None if ceiling is None else ceiling.five_hour,
        ),
        (
            SEVEN_DAY_KEY,
            snapshot.seven_day,
            config.effective_seven_day,
            None if ceiling is None else ceiling.seven_day,
        ),
    )
    due: list[CompactionDue] = [
        CompactionDue(name, window.used_percentage, window.resets_at)
        for name, window, threshold, limit in candidates
        if window is not None
        and window.resets_at > now
        and window.used_percentage >= threshold
        and (limit is None or (limit > threshold and window.used_percentage < limit))
    ]
    return max(due, key=lambda record: record.used_percent) if due else None
