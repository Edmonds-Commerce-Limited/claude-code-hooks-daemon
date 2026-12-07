"""Decide whether a session is due a compaction before the account limit (Plan 00479 Phase 9).

A compaction is a model call, so it is impossible once a usage window reaches its
limit. A session that hits the weekly limit with a large context stays down and
costs a full uncached re-read to resume. This module is the daemon's half of the
fix: a PURE decision that the status-line context sidecar records for the
supervisor, which alone decides when it is safe to inject ``/compact``.

Due means all of: the feature is enabled, the context is at or above the floor,
and a live subscription window trips one of two triggers (whichever fires first
wins; the threshold takes the label when both apply):

- ``threshold``: the window is at or above its percentage threshold.
- ``projected``: the window is at or above ``projection_floor_percent`` and its
  recent rise puts it at 100% in fewer than ``projected_minutes`` minutes. A floor
  at or above the window's threshold means this trigger can never fire for it.

A missing or expired reading is never due. A window whose host usage ceiling is at
or below its threshold, or that is already at or above its ceiling, is left to the
pause path, which compacts at the pause. Any ceiling at all owns its window for the
projection, which measures time to 100% while the pause comes sooner.

``UsageRiseMeter`` supplies the projection: a small in-memory, lock-guarded record
of recent readings (status-line renders are concurrent).
"""

from __future__ import annotations

import threading
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.config.models import UsageCompactionConfig
from claude_code_hooks_daemon.core.usage_snapshot import (
    FIVE_HOUR_KEY,
    SEVEN_DAY_KEY,
    UsageSnapshot,
    UsageWindow,
    read_recent_history,
)
from claude_code_hooks_daemon.utils.host_usage_ceiling import HostUsageCeiling

TRIGGER_THRESHOLD: Final[str] = "threshold"
TRIGGER_PROJECTED: Final[str] = "projected"

#: Readings older than this are forgotten; the rate is taken over this span at most.
LOOKBACK_SECONDS: Final[float] = 30 * 60.0
#: A reading must be at least this old to give a rate; a shorter span is too noisy.
MIN_SAMPLE_AGE_SECONDS: Final[float] = 5 * 60.0
#: Upper bound on readings kept per (window, resets_at).
MAX_SAMPLES_PER_KEY: Final[int] = 512
#: An unchanged reading is stored at most this often. One handler serves every session
#: and each render re-observes the same reading, so without this the bound above would
#: push out the old samples the rate needs.
MIN_SAMPLE_SPACING_SECONDS: Final[float] = 30.0
#: A reading this many points above the key's last one is taken as another account
#: sharing the reset time, not a climb; the key's samples are dropped.
MAX_JUMP_POINTS: Final[float] = 25.0

_SECONDS_PER_MINUTE: Final[float] = 60.0
_FULL_PERCENT: Final[float] = 100.0
_MINUTES_DECIMALS: Final[int] = 1

_MeterKey = tuple[str, int]


def _history_reading(raw: object) -> tuple[float, int] | None:
    """``(used_percentage, resets_at)`` from one window of a history line, or None."""
    if not isinstance(raw, Mapping):
        return None
    used = raw.get("used_percentage")
    resets_at = raw.get("resets_at")
    if isinstance(used, bool) or not isinstance(used, int | float):
        return None
    if isinstance(resets_at, bool) or not isinstance(resets_at, int):
        return None
    return float(used), resets_at


class UsageRiseMeter:
    """Thread-safe record of recent usage readings, giving minutes until a window is full.

    Samples are keyed by ``(window, resets_at)``, so a window reset, or a different
    account (a different reset time), starts from nothing.
    """

    def __init__(self) -> None:
        # Re-entrant because seeding holds the lock while it feeds ``observe``, so a
        # concurrent render cannot slip a live reading in ahead of the older seeded ones.
        self._lock = threading.RLock()
        self._samples: dict[_MeterKey, deque[tuple[float, float]]] = {}
        self._seeded = False

    @property
    def seeded(self) -> bool:
        """True once ``seed_from_history`` has run, so the history is not read again."""
        with self._lock:
            return self._seeded

    def seed_from_history(self, history_file: Path, weekly_resets_at: int, now: float) -> None:
        """Start from this account's recent history lines; only the first call reads.

        Only the history file's tail is read, and only lines for ``weekly_resets_at``
        inside the lookback count. Each line's readings go through ``observe``, so the
        meter's fall and jump rules apply to them. A reading older than the newest one
        the meter already holds for its window is skipped, so seeding after live
        readings never lands behind them. A missing or torn history seeds nothing and
        never raises.
        """
        with self._lock:
            if self._seeded:
                return
            self._seeded = True
            for record in read_recent_history(
                history_file, weekly_resets_at, now - LOOKBACK_SECONDS
            ):
                observed_at = float(record["observed_at"])
                for name in (FIVE_HOUR_KEY, SEVEN_DAY_KEY):
                    reading = _history_reading(record.get(name))
                    if reading is None:
                        continue
                    held = self._samples.get((name, reading[1]))
                    if held and observed_at < held[-1][0]:
                        continue
                    self.observe(name, reading[0], reading[1], observed_at)

    def observe(self, window: str, used_percent: float, resets_at: int, observed_at: float) -> None:
        """Record a reading taken at ``observed_at`` and forget what is past the lookback.

        An unchanged reading within ``MIN_SAMPLE_SPACING_SECONDS`` of the last one is
        not stored. A reading below the last one, or above it by more than
        ``MAX_JUMP_POINTS``, restarts the key (a reset or another account).
        """
        with self._lock:
            samples = self._samples.setdefault(
                (window, resets_at), deque(maxlen=MAX_SAMPLES_PER_KEY)
            )
            if samples:
                last_stamp, last_percent = samples[-1]
                if used_percent < last_percent or used_percent - last_percent > MAX_JUMP_POINTS:
                    samples.clear()
                elif (
                    used_percent == last_percent
                    and observed_at - last_stamp < MIN_SAMPLE_SPACING_SECONDS
                ):
                    return
            samples.append((observed_at, used_percent))
            cutoff = observed_at - LOOKBACK_SECONDS
            for key in list(self._samples):
                recent = self._samples[key]
                while recent and recent[0][0] < cutoff:
                    recent.popleft()
                if not recent:
                    del self._samples[key]

    def sample_count(self, window: str, resets_at: int) -> int:
        """How many readings are held for the window."""
        with self._lock:
            return len(self._samples.get((window, resets_at), ()))

    def minutes_to_limit(
        self, window: str, used_percent: float, resets_at: int, now: float
    ) -> float | None:
        """Minutes until the window reaches 100% at its recent rate, or None.

        The rate runs from the oldest reading inside the lookback that is at least
        ``MIN_SAMPLE_AGE_SECONDS`` old. No such reading, or a flat or falling
        window, gives None.
        """
        with self._lock:
            samples = list(self._samples.get((window, resets_at), ()))
        oldest = next(
            (
                (stamp, percent)
                for stamp, percent in samples
                if now - LOOKBACK_SECONDS <= stamp <= now - MIN_SAMPLE_AGE_SECONDS
            ),
            None,
        )
        if oldest is None:
            return None
        stamp, percent = oldest
        rate_per_minute = (used_percent - percent) / ((now - stamp) / _SECONDS_PER_MINUTE)
        if rate_per_minute <= 0:
            return None
        return (_FULL_PERCENT - used_percent) / rate_per_minute


@dataclass(frozen=True, slots=True)
class CompactionDue:
    """The window that tripped a pre-limit compaction trigger.

    Attributes:
        window: ``five_hour`` or ``seven_day``.
        used_percent: The window's used percentage when it was read.
        resets_at: Epoch seconds at which the window rolls over.
        trigger: ``threshold`` or ``projected`` (threshold wins when both apply).
        minutes_to_limit: The projection in minutes; set only when projected.
    """

    window: str
    used_percent: float
    resets_at: int
    trigger: str = TRIGGER_THRESHOLD
    minutes_to_limit: float | None = None

    def as_dict(self) -> dict[str, str | float | int]:
        """The record as written into the context sidecar."""
        record: dict[str, str | float | int] = {
            "window": self.window,
            "used_percent": self.used_percent,
            "resets_at": self.resets_at,
            "trigger": self.trigger,
        }
        if self.minutes_to_limit is not None:
            record["minutes_to_limit"] = round(self.minutes_to_limit, _MINUTES_DECIMALS)
        return record


def _trigger(
    window: UsageWindow,
    threshold: float,
    minutes: float | None,
    config: UsageCompactionConfig,
) -> str | None:
    """The trigger that fired for the window, or None."""
    if window.used_percentage >= threshold:
        return TRIGGER_THRESHOLD
    if (
        config.projected_minutes > 0
        and window.used_percentage >= config.projection_floor_percent
        and minutes is not None
        and minutes < config.projected_minutes
    ):
        return TRIGGER_PROJECTED
    return None


def pre_limit_compaction_due(
    snapshot: UsageSnapshot | None,
    context_tokens: float,
    config: UsageCompactionConfig,
    ceiling: HostUsageCeiling | None = None,
    *,
    now: float,
    minutes_to_limit: Mapping[str, float] | None = None,
) -> CompactionDue | None:
    """The due record, or None when no compaction is due.

    Args:
        snapshot: The live usage windows, or None when none were read.
        context_tokens: Tokens the session's context holds.
        config: The ``usage_compaction`` block.
        ceiling: The host's usage ceiling, when one applies; a window whose
            ceiling is at or below its threshold is left to the pause path, and a
            window with any ceiling is never due on the projection.
        now: Epoch seconds, so a window past its ``resets_at`` reads as absent.
        minutes_to_limit: Projected minutes until each window (by name) is full.

    Returns:
        The tripped window (the higher percentage when both tripped; an exact tie
        goes to ``five_hour``, the first candidate), or None. A window already at
        or above its ceiling is paused, and the pause owns that compaction.
    """
    if snapshot is None or not config.enabled or context_tokens < config.min_context_tokens:
        return None
    projections = minutes_to_limit or {}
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
    due: list[CompactionDue] = []
    for name, window, threshold, limit in candidates:
        if window is None or window.resets_at <= now:
            continue
        minutes = projections.get(name)
        fired = _trigger(window, threshold, minutes, config)
        if fired is None:
            continue
        trigger = fired
        if limit is not None:
            # The projection measures time to 100%, but any ceiling pauses earlier and
            # the pause compacts, so a ceilinged window is never due on a projection.
            if trigger == TRIGGER_PROJECTED:
                continue
            if not (limit > threshold and window.used_percentage < limit):
                continue
        due.append(
            CompactionDue(
                name,
                window.used_percentage,
                window.resets_at,
                trigger,
                minutes if trigger == TRIGGER_PROJECTED else None,
            )
        )
    return max(due, key=lambda record: record.used_percent) if due else None


def projected_minutes(
    meter: UsageRiseMeter,
    snapshot: UsageSnapshot,
    now: float,
    history_file: Callable[[], Path | None] | None = None,
) -> dict[str, float]:
    """Feed the snapshot's subscription windows to ``meter``; minutes until each is full.

    A window with no usable rate (too few readings, or flat) is left out. With a
    ``history_file`` resolver and a weekly window, a meter that has not been seeded yet
    starts from that account's recent history (once per meter), so the projection works
    straight after a daemon restart. The resolver is only called while the meter is
    unseeded, so a seeded meter does no path work; one that returns None leaves the
    meter unseeded.
    """
    if history_file is not None and snapshot.seven_day is not None and not meter.seeded:
        path = history_file()
        if path is not None:
            meter.seed_from_history(path, snapshot.seven_day.resets_at, now)
    minutes: dict[str, float] = {}
    for name, window in (
        (FIVE_HOUR_KEY, snapshot.five_hour),
        (SEVEN_DAY_KEY, snapshot.seven_day),
    ):
        if window is None:
            continue
        meter.observe(name, window.used_percentage, window.resets_at, window.observed_at)
        projected = meter.minutes_to_limit(name, window.used_percentage, window.resets_at, now)
        if projected is not None:
            minutes[name] = projected
    return minutes


def status_context_tokens(hook_input: Mapping[str, object]) -> float:
    """Tokens the session's context holds, from the Status payload; 0 when it carries none."""
    context = hook_input.get("context_window")
    if not isinstance(context, Mapping):
        return 0.0
    total = context.get("total_input_tokens")
    if isinstance(total, int | float) and not isinstance(total, bool) and total > 0:
        # used_percentage is progress to the auto-compact trigger, not a share of the window.
        return float(total)
    used = float(context.get("used_percentage") or 0)
    size = int(context.get("context_window_size") or 0)
    return used * size / _FULL_PERCENT
