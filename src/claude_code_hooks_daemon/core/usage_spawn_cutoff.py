"""Decide whether new parallel work is cut off near the account usage limit (Plan 00479 Task 7.1).

Below the usage pause sits a softer tier (#104): once either subscription window
reaches its spawn cutoff (95% by default), the main thread may not start NEW
parallel work: a sub-agent (``Agent``/``Task``), a ``Workflow``, or a ``Bash`` call
with ``run_in_background``. Single-threaded work carries on and running sub-agents
are never touched; the main thread winds up instead.

This module is the PURE part: which tool calls are spawns (:func:`spawn_kind`),
which host block applies (:func:`resolve_spawn_cutoff_config`) and whether a
reading trips the cutoff (:func:`spawn_cutoff_due`). Reading the snapshot, the
config and the owner's override is ``utils.usage_spawn_cutoff``.

A window counts only when its reading is live (before ``resets_at``) and fresh
(seen within the caller's age limit), so a stale or absent reading never cuts off
(Plan 00479 Task 4.7's rule). A window whose host usage ceiling is at or below its
cutoff threshold belongs to the pause, which already refuses every spawn, so the
cutoff stands down for it (the same ceiling rule as Task 9.4).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from claude_code_hooks_daemon.config.models import Config, UsageSpawnCutoffConfig
from claude_code_hooks_daemon.constants.tools import SUBAGENT_DISPATCH_TOOL_NAMES, ToolName
from claude_code_hooks_daemon.core.usage_snapshot import (
    FIVE_HOUR_KEY,
    SEVEN_DAY_KEY,
    UsageSnapshot,
    UsageWindow,
)
from claude_code_hooks_daemon.utils.host_usage_ceiling import HostUsageCeiling

#: How each kind of spawn is named in the deny reason.
SPAWN_KIND_SUBAGENT: Final[str] = "a new sub-agent"
SPAWN_KIND_WORKFLOW: Final[str] = "a new workflow"
SPAWN_KIND_BACKGROUND_BASH: Final[str] = "a background Bash command"

#: The Bash tool's flag that starts the command detached.
RUN_IN_BACKGROUND_FIELD: Final[str] = "run_in_background"


@dataclass(frozen=True, slots=True)
class SpawnCutoff:
    """The window that tripped the spawn cutoff.

    Attributes:
        window: ``five_hour`` or ``seven_day``.
        used_percent: The window's used percentage when it was read.
        threshold: The cutoff threshold that window is at or above.
        resets_at: Epoch seconds at which the window rolls over.
    """

    window: str
    used_percent: float
    threshold: float
    resets_at: int


def spawn_kind(tool_name: object, tool_input: object) -> str | None:
    """What kind of new parallel work the call starts, or None when it starts none.

    Only a literal ``True`` ``run_in_background`` makes a ``Bash`` call a spawn.
    """
    if tool_name in SUBAGENT_DISPATCH_TOOL_NAMES:
        return SPAWN_KIND_SUBAGENT
    if tool_name == ToolName.WORKFLOW:
        return SPAWN_KIND_WORKFLOW
    if (
        tool_name == ToolName.BASH
        and isinstance(tool_input, Mapping)
        and tool_input.get(RUN_IN_BACKGROUND_FIELD) is True
    ):
        return SPAWN_KIND_BACKGROUND_BASH
    return None


def resolve_spawn_cutoff_config(config: Config, hostname: str) -> UsageSpawnCutoffConfig:
    """The spawn cutoff block for ``hostname``.

    The first ``hosts:`` entry, in config order, that matches the hostname and
    carries a ``usage_spawn_cutoff`` block replaces the top-level block whole;
    otherwise the top-level block applies.
    """
    for label, host in config.hosts.items():
        if host.usage_spawn_cutoff is not None and host.matches(label, hostname):
            return host.usage_spawn_cutoff
    return config.usage_spawn_cutoff


def _counts(window: UsageWindow | None, *, now: float, max_age: float) -> bool:
    """Whether the window is live and was seen within ``max_age`` seconds."""
    return window is not None and window.resets_at > now and now - window.observed_at <= max_age


def spawn_cutoff_due(
    snapshot: UsageSnapshot | None,
    config: UsageSpawnCutoffConfig,
    ceiling: HostUsageCeiling | None = None,
    *,
    now: float,
    max_reading_age_seconds: float,
) -> SpawnCutoff | None:
    """The tripped window, or None when new spawns are allowed.

    Args:
        snapshot: The usage windows, or None when none were read.
        config: The spawn cutoff block that applies to the host.
        ceiling: The host's usage ceiling; a window whose ceiling is at or below
            its cutoff threshold is left to the pause.
        now: Epoch seconds, for expiry and freshness.
        max_reading_age_seconds: A window seen longer ago than this is stale.

    Returns:
        The tripped window with the higher percentage (an exact tie goes to
        ``five_hour``), or None.
    """
    if snapshot is None or not config.enabled:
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
    tripped: list[SpawnCutoff] = []
    for name, window, threshold, limit in candidates:
        if window is None or not _counts(window, now=now, max_age=max_reading_age_seconds):
            continue
        if window.used_percentage < threshold:
            continue
        if limit is not None and limit <= threshold:
            continue
        tripped.append(SpawnCutoff(name, window.used_percentage, threshold, window.resets_at))
    return max(tripped, key=lambda cutoff: cutoff.used_percent) if tripped else None
