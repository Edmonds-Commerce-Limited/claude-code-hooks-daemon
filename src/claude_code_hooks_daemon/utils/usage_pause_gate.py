"""Shared logic of the usage pause (Plan 00479 Phase 4).

A session on a host with a usage ceiling PAUSES when a usage window reaches it:
every cron is replaced by ONE recurring resume cron (``RESUME_CRON_SCHEDULE``), the
session stops, and nothing wakes it but that cron. A hook cannot create or delete a
cron (``CronCreate``/``CronDelete`` are model tools), so the daemon DIRECTS the
model and then verifies what it did.

**The resume cron names no clock time**, so no host time zone can misplace it:
it fires every ten minutes. A tick before the pause's ``resume_at`` costs the model no
turn: it consults the in-memory usage snapshot, lifts the pause when a FRESH reading
(:data:`EARLY_READING_MAX_AGE_SECONDS`) is under the ceiling, re-bases the record's
``resume_at`` silently when a fresh reading is still over on a different window, and is
otherwise dropped. The first tick at or after ``resume_at`` re-reads usage and lifts the
pause as before. The early read trusts the same host-wide snapshot a held prompt does.
A pause whose cause is the account's HARD limit (:func:`hard_limit_holds`) takes none of
those early exits: it holds until ``resume_at``.

Every part of that protocol reads the same few facts, so they live here once:

- which windows are over the ceiling and when the pause ends
  (:func:`find_breaches`, :func:`build_pause`, :func:`resume_at_for`);
- whether a resume tick is due (:func:`resume_is_due`) and whether a cron is the
  resume cron (:func:`is_resume_schedule`);
- whether a session is paused (:func:`is_usage_paused`) -- the ONE predicate
  every continuation-forcing or cron-re-arming handler stands down on;
- the directive text each stage delivers.

**One predicate, the usage record, not ``cron_pause``.** ``utils.cron_pause``
is a CLI-set, 24-hour, per-declared-job exemption read inside the cron
enforcers. A usage pause is the opposite shape: written by the daemon, one per
SESSION rather than per job, ending at a window reset rather than after a fixed
TTL, and read by the supervisor as well (``utils.usage_pause``). Making the
gates read ``cron_pause`` would force a synthetic job id per declared job and a
TTL that is wrong by construction, and would leave the supervisor needing a
second record anyway. The pause record already exists (Task 4.5), so it is the
single source of truth and ``cron_pause`` is untouched.

**Fail open.** No project context, no record, an unreadable record, a different
session: not paused. The record's own validity rule (``UsagePause.is_live``)
bounds a stale record to ``resume_at`` plus a grace.
"""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from claude_code_hooks_daemon.config.models import Config, PersistentCronConfig
from claude_code_hooks_daemon.constants.protocol import HookInputField
from claude_code_hooks_daemon.constants.tools import ToolName
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.core.usage_snapshot import UsageSnapshot, UsageWindow
from claude_code_hooks_daemon.daemon.synthetic_traffic import is_synthetic_event
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs
from claude_code_hooks_daemon.utils.cron_enforcement import (
    FAILSAFE_CRON_SCHEDULE_HINT,
    declared_tick_prompt,
)
from claude_code_hooks_daemon.utils.cron_hosts import effective_hostname
from claude_code_hooks_daemon.utils.cron_tick import TickKind, classify_tick, tick_sentinel
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.host_usage_ceiling import (
    HostUsageCeiling,
    resolve_host_usage_ceiling,
)
from claude_code_hooks_daemon.utils.usage_environment import UsageEnvironment
from claude_code_hooks_daemon.utils.usage_pause import (
    CAUSE_HARD_LIMIT,
    WINDOW_FIVE_HOUR,
    WINDOW_SEVEN_DAY,
    UsagePause,
    clear_usage_pause,
    read_usage_override,
    read_usage_pause,
    usage_override_active,
    write_usage_pause,
)

logger = logging.getLogger(__name__)

#: Added to the latest reset so the resume cron fires after the window has
#: actually rolled over, not on the boundary where the snapshot may still read
#: the old window.
RESUME_MARGIN_SECONDS: Final[float] = 120.0

#: The resume cron's schedule: every ten minutes, the same expression in every time zone.
RESUME_CRON_SCHEDULE: Final[str] = "*/10 * * * *"

#: How old a window's reading may be for an EARLY resume tick (before ``resume_at``) to act
#: on it. The status line re-reads usage about once a second while the UI runs, so a window
#: not seen for this long means nothing is refreshing it. Fifteen minutes is the ten-minute
#: tick interval plus a margin of half a tick: a tick never judges a reading older than the
#: previous tick could have seen, and one missed refresh does not strand a lift.
EARLY_READING_MAX_AGE_SECONDS: Final[float] = 900.0

#: An early tick that finds usage still over re-bases the record only when the new resume time
#: differs from the recorded one by more than this (one tick interval): a smaller shift cannot
#: change which tick lifts the pause, so rewriting the record for it is churn.
REBASE_TOLERANCE_SECONDS: Final[float] = 600.0

#: The only tools a paused session may use: just enough to replace its crons and to
#: wind up its subagents. ToolSearch is among them because the cron tools are deferred
#: (their schemas load only through it, ``constants/tools.py``). Neither dispatch tool
#: (``SUBAGENT_DISPATCH_TOOL_NAMES``) is: no new subagent starts while paused.
PAUSE_ALLOWED_TOOLS: Final[frozenset[str]] = frozenset(
    {
        ToolName.CRON_LIST,
        ToolName.CRON_DELETE,
        ToolName.CRON_CREATE,
        ToolName.TOOL_SEARCH,
        ToolName.SEND_MESSAGE,
        ToolName.TASK_STOP,
    }
)

#: The resume cron's prompt. Its first line is the daemon tick
#: sentinel, which is how the gate tells this tick from the owner.
USAGE_RESUME_PROMPT: Final[str] = (
    f"{tick_sentinel(TickKind.USAGE_RESUME)}\n"
    "USAGE PAUSE RESUME CHECK: the subscription usage window this session paused on "
    "should have reset. The daemon re-reads usage and tells you whether to resume "
    "or to stay paused."
)


@dataclass(frozen=True)
class UsageBreach:
    """One usage window at or above its ceiling, or at or above the override backstop.

    ``backstop`` marks a window over the backstop (:class:`UsageBackstopConfig`) rather than
    over the host's ceiling; ``ceiling`` then holds the backstop threshold.
    """

    window: str
    used_percentage: float
    ceiling: float
    resets_at: int
    backstop: bool = False


def find_breaches(
    snapshot: UsageSnapshot | None, ceiling: HostUsageCeiling, *, backstop: bool = False
) -> list[UsageBreach]:
    """The live windows at or above their ceiling (or, with ``backstop``, their backstop).

    A window with no ceiling, an absent window or no snapshot never breaches
    (Task 4.7: missing data never pauses a session).
    """
    if snapshot is None:
        return []
    candidates: tuple[tuple[str, UsageWindow | None, float | None], ...] = (
        (WINDOW_FIVE_HOUR, snapshot.five_hour, ceiling.five_hour),
        (WINDOW_SEVEN_DAY, snapshot.seven_day, ceiling.seven_day),
    )
    return [
        UsageBreach(name, window.used_percentage, limit, window.resets_at, backstop)
        for name, window, limit in candidates
        if window is not None and limit is not None and window.used_percentage >= limit
    ]


def session_ceiling(config: Config, hook_input: Mapping[str, Any]) -> HostUsageCeiling:
    """The usage ceiling for the session's effective hostname (Plan 00470 Task 6.1)."""
    return resolve_host_usage_ceiling(config.hosts, effective_hostname(hook_input))


def _latest_breach(breaches: Sequence[UsageBreach]) -> UsageBreach:
    if not breaches:
        raise ValueError("a usage pause needs at least one breached window")
    return max(breaches, key=lambda breach: breach.resets_at)


def resume_at_for(breaches: Sequence[UsageBreach]) -> float:
    """When to resume: the latest ``resets_at`` among the breached windows plus the margin.

    Raises:
        ValueError: ``breaches`` is empty.
    """
    return _latest_breach(breaches).resets_at + RESUME_MARGIN_SECONDS


def _percent(value: float) -> str:
    """A percentage rounded DOWN, as the status line shows it, so 79.9 never reads as 80."""
    return f"{math.floor(value)}%"


def build_pause(session_id: str, breaches: Sequence[UsageBreach], *, now: float) -> UsagePause:
    """The pause record for ``breaches``.

    The record's window is the one that sets the resume time; the reason names
    every breached window.

    Raises:
        ValueError: ``breaches`` is empty.
    """
    deciding = _latest_breach(breaches)
    reason = "; ".join(
        f"{b.window} window at {_percent(b.used_percentage)} "
        f"({'backstop' if b.backstop else 'ceiling'} {_percent(b.ceiling)})"
        for b in breaches
    )
    return UsagePause(
        session_id=session_id,
        paused_at=now,
        resume_at=resume_at_for(breaches),
        window=deciding.window,
        used_percentage=deciding.used_percentage,
        ceiling=deciding.ceiling,
        reason=reason,
    )


def resume_time_text(resume_at: float) -> str:
    """``resume_at`` as ``YYYY-MM-DD HH:MM UTC``, whatever the host's time zone."""
    return f"{datetime.fromtimestamp(resume_at, UTC):%Y-%m-%d %H:%M} UTC"


def is_resume_schedule(schedule: str) -> bool:
    """Whether ``schedule`` is :data:`RESUME_CRON_SCHEDULE` (whitespace aside)."""
    return schedule.split() == RESUME_CRON_SCHEDULE.split()


def resume_is_due(pause: UsagePause, *, now: float) -> bool:
    """Whether a resume tick at ``now`` may end (or re-check) the pause."""
    return now >= pause.resume_at


def hard_limit_holds(pause: UsagePause, *, now: float) -> bool:
    """Whether ``pause`` holds at ``now`` whatever any usage reading or ceiling says.

    True for a :data:`CAUSE_HARD_LIMIT` record before its ``resume_at`` (Plan 00523
    Phase 2b): the account's hard limit fails every request until the reset, so a
    reading under this host's ceiling, or a host with no ceiling, is no reason to lift
    it. A ceiling record never holds by this rule.
    """
    return pause.cause == CAUSE_HARD_LIMIT and not resume_is_due(pause, now=now)


def is_resume_tick(hook_input: Mapping[str, Any]) -> bool:
    """Whether this prompt is the usage pause's own resume cron firing."""
    tick = classify_tick(hook_input.get(HookInputField.PROMPT))
    return tick is not None and tick.kind is TickKind.USAGE_RESUME


def tool_allowed_while_paused(tool_name: object) -> bool:
    """Whether a paused session may use ``tool_name``."""
    return isinstance(tool_name, str) and tool_name in PAUSE_ALLOWED_TOOLS


def untracked_dir() -> Path | None:
    """The daemon's untracked directory, or None when there is no project context."""
    try:
        return ProjectContext.daemon_untracked_dir()
    except RuntimeError as exc:
        log_and_continue(
            logger,
            exc,
            reason="without a project context there is nowhere to read or write a pause record (None), so no usage pause applies",
            level=logging.DEBUG,
        )
        return None


def active_usage_pause(session_id: str, *, now: float | None = None) -> UsagePause | None:
    """The live usage pause for ``session_id``, or None.

    TOTAL: any ``OSError``/``ValueError``/``RuntimeError`` reading the record is "not
    paused", with a warning. A pause only ever restricts, so a broken record must
    never deny a tool, trap a Stop or silence a safety handler (the chain turns an
    exception from a SAFETY handler into a DENY).
    """
    if not session_id:
        return None
    try:
        directory = untracked_dir()
        if directory is None:
            return None
        return read_usage_pause(directory, session_id, now=time.time() if now is None else now)
    except (OSError, ValueError, RuntimeError) as exc:
        log_and_continue(
            logger,
            exc,
            reason="an unreadable pause record is treated as no pause (None): this runs inside safety handlers on every call, and a record that cannot be read must not deny or stop the session",
        )
        return None


def is_usage_paused(session_id: str, *, now: float | None = None) -> bool:
    """Whether ``session_id`` is paused on its usage ceiling.

    THE predicate: every handler that forces continuation or re-arms a cron
    stands down on this one answer.
    """
    return active_usage_pause(session_id, now=now) is not None


def hook_is_usage_paused(hook_input: Mapping[str, Any], *, now: float | None = None) -> bool:
    """:func:`is_usage_paused` for the session a hook payload belongs to."""
    return is_usage_paused(str(hook_input.get(HookInputField.SESSION_ID) or ""), now=now)


_ALLOWED_TOOLS_TEXT: Final[str] = (
    "CronList, CronDelete, CronCreate, ToolSearch, SendMessage and TaskStop"
)

_WIND_UP_STEP: Final[str] = (
    "Subagents: do not start new subagents (starting one is refused). Let running "
    "subagents finish; you may SendMessage them to wrap up and report. Stop idle or "
    "finished teammates with TaskStop; do not stop one that is still working."
)


def _steps(pause: UsagePause, *, wind_up_subagents: bool = False) -> list[str]:
    """The numbered steps every pause directive ends with."""
    until = resume_time_text(pause.resume_at)
    steps = [
        "The cron tools are deferred: if their schemas are not loaded, load them "
        "with ToolSearch (query `select:CronList,CronDelete,CronCreate`) first.",
        "CronList - list every cron in this session.",
        "CronDelete EVERY cron listed: the failsafe recovery cron, every "
        "persistent_crons job, the watchdog, anything else. They are re-established "
        "when the pause lifts, so deleting them is correct.",
        f"CronCreate ONE cron: schedule `{RESUME_CRON_SCHEDULE}`, recurring: true, "
        "durable: false, with this exact prompt, first line included:\n"
        + "\n".join(f"       {line}" for line in USAGE_RESUME_PROMPT.splitlines())
        + "\n     It fires every ten minutes whatever the time zone; the daemon drops its "
        f"ticks until {until} at no cost, then re-reads usage and lifts the pause.",
    ]
    if wind_up_subagents:
        steps.append(_WIND_UP_STEP)
    steps.append(
        f"Stop with `STOPPING BECAUSE: usage paused until {until}`. "
        "The stop is accepted once exactly that one cron remains."
    )
    return [f"  {number}. {step}" for number, step in enumerate(steps)]


def _describe(pause: UsagePause) -> str:
    return (
        f"{pause.window} window at {_percent(pause.used_percentage)} "
        f"(ceiling {_percent(pause.ceiling)})"
    )


def render_pause_directive(pause: UsagePause) -> str:
    """The directive delivered when a session first crosses its ceiling."""
    lines = [
        f"USAGE CEILING REACHED - this session is PAUSED until "
        f"{resume_time_text(pause.resume_at)}.",
        "",
        f"Usage: {pause.reason}. This host stops taking on work at its ceiling so the "
        "account is not driven into its hard limit; the window resets, and a single "
        "resume cron brings the session back then.",
        "",
        "Do NOT act on the request that arrived with this message (a prompt, a cron "
        "tick or a supervisor message): it is refused for now. Every tool except "
        f"{_ALLOWED_TOOLS_TEXT} is denied until the pause ends. "
        "Do exactly this and nothing else:",
        "",
        *_steps(pause, wind_up_subagents=True),
    ]
    return "\n".join(lines)


def render_stop_directive(pause: UsagePause, *, found: int, problem: str | None = None) -> str:
    """The Stop-block reason while the session's crons are not yet exactly the resume cron.

    Args:
        pause: The live pause.
        found: How many crons ``session_crons`` holds.
        problem: Why a single resume cron was still refused (its schedule), if so.
    """
    noun = "cron" if found == 1 else "crons"
    lines = [
        f"USAGE PAUSE NOT COMPLETE - session_crons holds {found} {noun}, and a paused "
        "session may stop only when exactly ONE cron remains: the resume cron.",
        *([problem] if problem else []),
        "",
        f"Paused on: {_describe(pause)}, until {resume_time_text(pause.resume_at)}.",
        "",
        "Do exactly this and nothing else:",
        "",
        *_steps(pause),
    ]
    return "\n".join(lines)


def render_still_over_directive(pause: UsagePause) -> str:
    """The directive when the resume cron fired but usage is STILL over the ceiling."""
    until = resume_time_text(pause.resume_at)
    lines = [
        f"USAGE STILL OVER THE CEILING - {_describe(pause)}. The session stays PAUSED, "
        f"until {until}.",
        "",
        "Do NOT resume work. Do NOT create another cron: the recurring resume cron "
        f"(`{RESUME_CRON_SCHEDULE}`) is already in place, and the daemon drops its ticks "
        f"until {until} at no cost. Every tool except {_ALLOWED_TOOLS_TEXT} is denied. "
        f"Stop with `STOPPING BECAUSE: usage paused until {until}`; the stop is accepted "
        "while exactly that one cron remains.",
    ]
    return "\n".join(lines)


def render_resume_lifted_directive(
    *,
    jobs: Sequence[PersistentCronConfig] = (),
    failsafe_prompt: str | None = None,
    verified_under_ceiling: bool = True,
) -> str:
    """The directive when the pause ends: re-establish crons, continue.

    Args:
        jobs: The ``persistent_crons`` jobs declared for this host.
        failsafe_prompt: The canonical failsafe cron prompt when this session
            should have a failsafe cron that no declared job already supplies.
        verified_under_ceiling: Whether a fresh usage read showed every window under
            the ceiling. False when the pause ended for another reason (the owner's
            override, a pause that could not be kept): the text then says usage was
            NOT confirmed, since claiming it is back under would be a statement
            nothing checked.
    """
    headline = (
        "USAGE PAUSE LIFTED - usage is back under the ceiling and the session may work again."
        if verified_under_ceiling
        else "USAGE PAUSE ENDED - usage was NOT confirmed back under the ceiling (the owner "
        "overrode the pause, or it could not be renewed). Work again, but expect to be "
        "paused again if usage is still over it."
    )
    lines = [
        headline,
        "",
        "1. CronList (load it with ToolSearch if its schema is not loaded). The recurring "
        "resume cron (its prompt starts `[tick:usage-resume]`) still fires every ten "
        "minutes: CronDelete it now so it does not outlive the pause.",
        "2. Re-establish this session's crons, creating only those not already "
        "listed (a duplicate fires twice):",
    ]
    if failsafe_prompt is not None:
        lines += [
            f"   - failsafe recovery cron: CronCreate recurring: true, durable: false, "
            f"on an off-:00 minute (e.g. `{FAILSAFE_CRON_SCHEDULE_HINT}`), prompt verbatim, "
            "first line included:",
            *(f"       {line}" for line in failsafe_prompt.splitlines()),
        ]
    for job in jobs:
        lines += [
            f"   - declared job `{job.id}`: CronCreate recurring: true, schedule "
            f"`{job.schedule}`, prompt verbatim, first line included:",
            *(f"       {line}" for line in declared_tick_prompt(job).splitlines()),
        ]
    if failsafe_prompt is None and not jobs:
        lines.append("   - none are declared for this host, so there is nothing to create.")
    lines += [
        "3. Then continue the active work where it stopped; the pause is over.",
    ]
    return "\n".join(lines)


def render_lift_not_recorded_note(*, expires_at: float) -> str:
    """Told instead of "lifted" when the record could not be removed.

    The tool and stop gates still read the record, so claiming a lift would send
    the model into tools that are about to be denied.
    """
    until = resume_time_text(expires_at)
    return (
        "USAGE PAUSE: usage is back under the ceiling, but the pause record could NOT be "
        f"removed, so the pause is NOT lifted yet: tools other than {_ALLOWED_TOOLS_TEXT} "
        f"stay denied until it expires ({until}) or a human runs "
        f"`! {daemon_cli_command_for_docs('usage-pause', 'clear')}`. Do not start new work."
    )


# --- Entry: shared by the prompt, tool and stop gates ---------------------------------
# The gates read the world through ``utils.usage_environment.UsageEnvironment``.


def current_breaches(hook_input: Mapping[str, Any], env: UsageEnvironment) -> list[UsageBreach]:
    """The windows over this session's host ceiling right now, logging why when none.

    Every "no" is a debug line naming the reason (Task 4.7): no ceiling for the host,
    no snapshot, or below the ceiling. An ``OSError`` reading the snapshot is "no data".
    """
    now = env.clock()
    hostname = effective_hostname(hook_input)
    ceiling = session_ceiling(env.config_loader(), hook_input)
    if not _has_ceiling(ceiling):
        logger.debug("usage_pause_gate: no usage ceiling for host %r, not pausing", hostname)
        return []
    snapshot = _read_snapshot(env, now)
    if snapshot is None:
        return []
    breaches = find_breaches(snapshot, ceiling)
    if not breaches:
        logger.debug("usage_pause_gate: usage below the ceiling for host %r", hostname)
    return breaches


def _has_ceiling(ceiling: HostUsageCeiling) -> bool:
    return ceiling.five_hour is not None or ceiling.seven_day is not None


def _read_snapshot(env: UsageEnvironment, now: float) -> UsageSnapshot | None:
    """The latest snapshot; None (logged) when there is none or it cannot be read."""
    snapshot: UsageSnapshot | None = None
    try:
        snapshot = env.usage_loader(now)
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason="an unreadable usage snapshot is no data (None), so no breach is found and the session is not paused on a reading nobody could take",
        )
    if snapshot is None:
        logger.debug("usage_pause_gate: no usage snapshot (no rate_limits seen)")
    return snapshot


def _reading_is_fresh(snapshot: UsageSnapshot, now: float) -> bool:
    """Whether the snapshot has a window and every window it has was seen recently enough.

    An absent window is not a stale one: it rolled over or the payload never carried it,
    and :func:`find_breaches` already reads it as under the ceiling.
    """
    windows = [w for w in (snapshot.five_hour, snapshot.seven_day) if w is not None]
    return bool(windows) and all(
        now - w.observed_at <= EARLY_READING_MAX_AGE_SECONDS for w in windows
    )


def fresh_breaches(
    hook_input: Mapping[str, Any], env: UsageEnvironment
) -> list[UsageBreach] | None:
    """:func:`current_breaches`, but None when the reading is too old to act on early.

    For a resume tick that fired BEFORE ``resume_at``: it may only act on a reading
    every present window of which was seen within :data:`EARLY_READING_MAX_AGE_SECONDS`.
    A host with no ceiling needs no reading, so it yields ``[]`` as :func:`current_breaches`
    does.
    """
    now = env.clock()
    ceiling = session_ceiling(env.config_loader(), hook_input)
    if not _has_ceiling(ceiling):
        return []
    snapshot = _read_snapshot(env, now)
    if snapshot is None or not _reading_is_fresh(snapshot, now):
        logger.debug("usage_pause_gate: no fresh usage reading, an early resume tick holds")
        return None
    return find_breaches(snapshot, ceiling)


def _override_in_force(hook_input: Mapping[str, Any], now: float) -> bool:
    """Whether the owner's override covers this session; an unreadable marker counts."""
    session_id = str(hook_input.get(HookInputField.SESSION_ID) or "")
    directory = untracked_dir()
    return (
        bool(session_id)
        and directory is not None
        and usage_override_active(directory, session_id, now=now)
    )


def _above_ceiling(backstop: float, ceiling: float | None) -> float:
    """The backstop for one window, never below the host's ceiling for it.

    An override must not pause EARLIER than no override would: with a ceiling of 98 and a
    backstop of 95 the session runs to 98 either way, and the backstop only applies above it.
    """
    return backstop if ceiling is None else max(backstop, ceiling)


def _backstop_breaches(
    hook_input: Mapping[str, Any], env: UsageEnvironment, *, require_fresh: bool
) -> list[UsageBreach] | None:
    """The windows at or above the backstop; None when ``require_fresh`` and the reading is old."""
    config = env.config_loader()
    backstop = config.usage_backstop
    if not backstop.enabled:
        return []
    now = env.clock()
    snapshot = _read_snapshot(env, now)
    if snapshot is None:
        return None if require_fresh else []
    if require_fresh and not _reading_is_fresh(snapshot, now):
        return None
    ceiling = session_ceiling(config, hook_input)
    limits = HostUsageCeiling(
        _above_ceiling(backstop.effective_five_hour, ceiling.five_hour),
        _above_ceiling(backstop.effective_seven_day, ceiling.seven_day),
        (),
    )
    return find_breaches(snapshot, limits, backstop=True)


def pause_breaches(hook_input: Mapping[str, Any], env: UsageEnvironment) -> list[UsageBreach]:
    """The windows that must pause this session right now (Plan 00479 Task 6.2).

    The host's ceiling breaches (:func:`current_breaches`), except while the owner's
    override is in force: the override suppresses the ceiling, but never the backstop, so
    then only the windows at or above the backstop count, ceiling or no ceiling.
    """
    if _override_in_force(hook_input, env.clock()):
        return _backstop_breaches(hook_input, env, require_fresh=False) or []
    return current_breaches(hook_input, env)


def fresh_pause_breaches(
    hook_input: Mapping[str, Any], env: UsageEnvironment
) -> list[UsageBreach] | None:
    """:func:`pause_breaches`, but None when the reading is too old for an early tick to act on."""
    if _override_in_force(hook_input, env.clock()):
        return _backstop_breaches(hook_input, env, require_fresh=True)
    return fresh_breaches(hook_input, env)


#: The command Claude Code and the supervisor use to compact a session.
COMPACT_COMMAND: Final[str] = "/compact"


def is_compaction_prompt(hook_input: Mapping[str, Any]) -> bool:
    """Whether the prompt is the ``/compact`` command, with or without arguments.

    A held session must still compact (the compaction before the limit, Phase 9, and the
    supervisor's compact at a pause), so the gates let this one prompt through. A
    different word that merely starts with it (``/compactor``) is not the command.
    """
    prompt = hook_input.get(HookInputField.PROMPT)
    if not isinstance(prompt, str):
        return False
    return prompt == COMPACT_COMMAND or prompt.startswith(
        (f"{COMPACT_COMMAND} ", f"{COMPACT_COMMAND}\n")
    )


def rebase_pause(
    record: UsagePause, breaches: Sequence[UsageBreach], env: UsageEnvironment
) -> bool:
    """Move ``record``'s resume time to the one ``breaches`` imply, when it differs materially.

    Returns whether the record was rewritten. False means it is left as it is: the times
    agree within :data:`REBASE_TOLERANCE_SECONDS`, there is no project context, or the write
    failed (the old record still holds the pause, so a failed re-base never lifts it).
    ``paused_at`` is kept: when the pause began has not changed.
    """
    resume_at = resume_at_for(breaches)
    if abs(resume_at - record.resume_at) <= REBASE_TOLERANCE_SECONDS:
        return False
    directory = untracked_dir()
    if directory is None:
        return False
    rebased = replace(
        build_pause(record.session_id, breaches, now=env.clock()),
        paused_at=record.paused_at,
        cause=record.cause,
    )
    try:
        write_usage_pause(directory, rebased)
    except (OSError, ValueError) as exc:
        log_and_continue(
            logger,
            exc,
            reason="a re-base that cannot be written leaves the old record in force, which still holds the pause",
        )
        return False
    logger.warning(
        "usage_pause_gate: re-based the pause from %s to %s (%s)",
        resume_time_text(record.resume_at),
        resume_time_text(rebased.resume_at),
        rebased.reason,
    )
    return True


def start_pause(
    session_id: str, breaches: Sequence[UsageBreach], env: UsageEnvironment
) -> UsagePause | None:
    """Record a pause for ``breaches``; None (no pause) when it must not or cannot be.

    Not entered for an empty session id, the owner's override
    (``usage-pause clear``), no project context, or a record that cannot be written
    AND read back identically: every other gate reads this record, so a directive
    without one could not be enforced, and a record this process can write but not
    read would be re-entered on every call (a deny/stop loop).
    """
    if not session_id or not breaches:
        return None
    now = env.clock()
    directory = untracked_dir()
    if directory is None:
        return None
    if usage_override_active(directory, session_id, now=now) and not all(
        breach.backstop for breach in breaches
    ):
        logger.info("usage_pause_gate: the owner's override is active, not pausing")
        return None
    pause = build_pause(session_id, breaches, now=now)
    try:
        write_usage_pause(directory, pause)
    except (OSError, ValueError) as exc:
        log_and_continue(
            logger,
            exc,
            reason="a pause record that cannot be written means no pause is entered (None): every other gate reads that record, so a directive without one could not be enforced",
        )
        return None
    if read_usage_pause(directory, session_id, now=now) != pause:
        logger.warning(
            "usage_pause_gate: the pause record could not be read back as written, not pausing"
        )
        try:
            clear_usage_pause(directory, session_id)
        except OSError as exc:
            log_and_continue(
                logger,
                exc,
                reason="an unreadable record that cannot be removed is still not enforced as a pause (None is returned below), so the session is not held by it",
            )
        return None
    logger.warning("usage_pause_gate: pausing session %s: %s", session_id, pause.reason)
    return pause


def try_start_pause(hook_input: Mapping[str, Any], env: UsageEnvironment) -> UsagePause | None:
    """Enter the pause if this session's host ceiling is reached; total, fails open.

    Synthetic traffic (a probe, a harness, a test) is never paused: it is not a
    session spending the account's usage, and a pause would replace the verdict
    of the handler it exists to exercise with the pause directive.
    """
    session_id = str(hook_input.get(HookInputField.SESSION_ID) or "")
    if not session_id:
        return None
    if is_synthetic_event(hook_input):
        logger.debug("usage_pause_gate: synthetic traffic is never paused (%s)", session_id)
        return None
    try:
        return start_pause(session_id, pause_breaches(hook_input, env), env)
    except Exception as exc:
        # Deliberately broad: this runs inside a SAFETY handler on every tool call, and
        # the chain turns any exception from one into a DENY of the call.
        log_and_continue(
            logger,
            exc,
            reason="an evaluation that raises means no pause is entered (None): this runs inside a SAFETY handler on every tool call, and the chain would turn any exception from one into a DENY of the call",
        )
        return None


def override_end_text(until: float, *, now: float) -> str:
    """An override's end as ``HH:MM UTC``, with the date when it is not today (UTC)."""
    end = datetime.fromtimestamp(until, UTC)
    if end.date() == datetime.fromtimestamp(now, UTC).date():
        return f"{end:%H:%M} UTC"
    return f"{end:%Y-%m-%d %H:%M} UTC"


def override_notices(hook_input: Mapping[str, Any], env: UsageEnvironment) -> list[str]:
    """The line telling a session the owner's override suppresses its ceiling; ``[]`` for none.

    With a readable marker: only while a window is over its ceiling, so it never nags.
    With a marker that exists but cannot be read (the override still holds, with no known
    end): always, because that override would otherwise be silent. No data and no ceiling
    say nothing (Task 4.7). Total: this runs inside a SAFETY handler, where the chain turns
    any exception into a DENY of the prompt, so a failure is no notice.
    """
    try:
        return _override_notices(hook_input, env)
    except Exception as exc:
        # Deliberately broad, as in try_start_pause: a notice is advice only.
        log_and_continue(
            logger,
            exc,
            reason="an evaluation that raises means no override notice ([]): this runs inside a SAFETY handler and the chain would turn any exception from one into a DENY of the prompt",
        )
        return []


def _override_notices(hook_input: Mapping[str, Any], env: UsageEnvironment) -> list[str]:
    session_id = str(hook_input.get(HookInputField.SESSION_ID) or "")
    if not session_id or is_synthetic_event(hook_input):
        return []
    now = env.clock()
    directory = untracked_dir()
    if directory is None:
        return []
    override = read_usage_override(directory, session_id, now=now)
    if override is None:
        return []
    limit = _backstop_text(env.config_loader())
    if override.until is None:
        return [
            "USAGE CEILING SUPPRESSED: the owner's override (`usage-pause clear`) suppresses "
            f"the pause, and its marker cannot be read ({override.path}), so its end is "
            "unknown and it holds until the marker is fixed or deleted. " + limit
        ]
    breaches = current_breaches(hook_input, env)
    if not breaches:
        return []
    over = "; ".join(
        f"{b.window} at {_percent(b.used_percentage)} (ceiling {_percent(b.ceiling)})"
        for b in breaches
    )
    return [
        f"USAGE CEILING SUPPRESSED: {over}. The owner's override (`usage-pause clear`) "
        f"suppresses the pause until {override_end_text(override.until, now=now)}. " + limit
    ]


def _backstop_text(config: Config) -> str:
    """What the override can no longer suppress: the backstop's percentages, or the old risk."""
    backstop = config.usage_backstop
    if not backstop.enabled:
        return (
            "The usage backstop is off, so this session is NOT paused even if usage is over "
            "the ceiling, up to the account's hard limit, where requests fail with HTTP 429."
        )
    return (
        "This session is NOT paused below the usage backstop (usage_backstop: "
        f"{_percent(backstop.effective_five_hour)} of the 5-hour window, "
        f"{_percent(backstop.effective_seven_day)} of the 7-day window, or the host's "
        "ceiling if that is higher); at or above it the session is paused whatever the "
        "override says."
    )


def clear_pause(session_id: str) -> bool:
    """Remove the session's pause record; False when a record could not be removed."""
    directory = untracked_dir()
    if directory is None:
        return True
    try:
        clear_usage_pause(directory, session_id)
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason="a pause record that cannot be removed is reported to the caller as False (not cleared), so the owner is told the clear did not happen",
        )
        return False
    return True
