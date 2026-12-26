"""The branch pool warning ladder (Plan 00619).

Each pool (open work, parked, merged) hard-stops branch creation at its block
point. This module warns well before that, by the share of the block point in
use: warn at 60 percent, strong at 80, very strong at 90 (configurable per pool,
thresholds rounded UP), block at 100. It changes nothing a guard denies or allows:
it only reads the pools and words the pressure.

The block point is where creation is actually refused, so the open pool's is
``wip.cap + wip.creation_grace`` and the parked and merged pools' is their cap.

Every surface (session start, the stop report, the every-prompt and every-tool-call
advisories) renders the same :class:`PoolPressure` through :func:`pressure_lines`.
On the every-call surfaces each level is said once per session and pool, and said
again only when the pool or its branch ledger changes (:class:`LadderThrottle`,
Plan 00656 R5): a warning repeated on every call is noise an agent learns to skip.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import IntEnum
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.config.models import BranchesConfig, BranchLadderConfig
from claude_code_hooks_daemon.constants.branch_guard import (
    POOL_DETACHED_CLAUSE,
    POOL_PARK_CLAUSE,
)
from claude_code_hooks_daemon.core.branch_cleanup import sweep_clean_command
from claude_code_hooks_daemon.core.branch_creation import (
    LABELS_RELATIVE_PATH,
    WorkGroup,
    open_pool_over_cap,
    open_refuse_at,
    read_labels,
    read_pools,
    work_rank,
)
from claude_code_hooks_daemon.core.branch_inventory import Pool
from claude_code_hooks_daemon.core.branch_open_pr_record import HandedPr, recorded_open_prs
from claude_code_hooks_daemon.utils.cli_command import (
    daemon_cli_command_for_docs,
    whole_reap_command,
)
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.spend_ledger import read_state, state_path, write_state

logger = logging.getLogger(__name__)

#: How long the every-call surfaces reuse one reading of the pools (seconds).
PRESSURE_CACHE_SECONDS: Final[float] = 10.0
_SECONDS_PER_DAY: Final[float] = 86400.0
#: A failed reading is remembered this long (seconds): a failing host pays for one
#: attempt per window, not one per tool call.
FAILURE_CACHE_SECONDS: Final[float] = 60.0
_ICON: Final[str] = "🌿"

#: How many branches with an open pull request one warning names.
_MOST_IN_REVIEW: Final[int] = 5

Labels = Mapping[str, Mapping[str, str | None]]


class LadderLevel(IntEnum):
    """How full a pool is, in order: nothing to say up to the block itself."""

    NONE = 0
    WARN = 1
    STRONG = 2
    VERY_STRONG = 3
    BLOCK = 4


def _threshold_count(base: int, percent: int) -> int:
    """The count at which ``percent`` of ``base`` is reached, rounded UP (integer maths)."""
    return -(-base * percent // 100)


def ladder_level(count: int, base: int, thresholds: BranchLadderConfig) -> LadderLevel:
    """The level of a pool holding ``count`` against a block point of ``base``.

    Thresholds that collapse onto the block point (a small ``base``) leave the
    highest level the count reaches: the pool is simply blocked at ``base``.
    """
    if count >= base:
        return LadderLevel.BLOCK
    for level, percent in (
        (LadderLevel.VERY_STRONG, thresholds.very_strong),
        (LadderLevel.STRONG, thresholds.strong),
        (LadderLevel.WARN, thresholds.warn),
    ):
        if count >= _threshold_count(base, percent):
            return level
    return LadderLevel.NONE


def pool_base(config: BranchesConfig, pool: Pool) -> int:
    """The count at which creation is refused: the 100 percent of the ladder."""
    if pool == Pool.OPEN:
        return open_refuse_at(config)
    # A cap is the number allowed: the parked and merged pools refuse one past it.
    return config.effective_pool_cap(pool) + 1


#: The state-document kind the throttle keeps per session (one file per pool).
_THROTTLE_STATE_KIND: Final[str] = "branch_ladder_told"
_TOLD_KEY: Final[str] = "told"


class LadderThrottle:
    """The highest level each session has been told about each pool (Plan 00656 R5).

    A level is said only when it rises above what the session was already told, and
    the record clears only when a readable pass finds the pool below warn (#391).
    Neither the count nor the branch names re-arm it: another seat's short-lived
    branch, or a count wobbling across a threshold, is not news to this session. The
    creation guard still refuses at the block point whether or not this repeats.

    ``untracked`` names the directory the record is kept under, so a daemon restart
    (one follows every merge) does not re-tell every session the whole ladder; with
    no directory the record is in memory only.
    """

    def __init__(self, *, untracked: Callable[[], Path | None] | None = None) -> None:
        self._told: dict[tuple[str | None, Pool], LadderLevel] = {}
        self._untracked = untracked
        self._lock = threading.Lock()

    def should_show(self, session_id: str | None, pool: Pool, level: LadderLevel) -> bool:
        """True when ``level`` is above what this session was told; records it."""
        if level == LadderLevel.NONE:
            self.clear(session_id, pool)
            return False
        with self._lock:
            told = self._recall(session_id, pool)
            if told is not None and level <= told:
                return False
            self._told[(session_id, pool)] = level
            self._persist(session_id, pool, {_TOLD_KEY: int(level)})
            return True

    def clear(self, session_id: str | None, pool: Pool) -> None:
        """Forget what this session was told about ``pool``: it fell below warn."""
        with self._lock:
            self._told.pop((session_id, pool), None)
            path = self._state_file(session_id, pool)
            # Only a record still on disk needs erasing: clear runs on every quiet tool
            # call, and rewriting an empty file each time is a write per call per pool.
            if path is not None and _TOLD_KEY in read_state(path):
                write_state(path, {})

    def _recall(self, session_id: str | None, pool: Pool) -> LadderLevel | None:
        key = (session_id, pool)
        if key in self._told:
            return self._told[key]
        path = self._state_file(session_id, pool)
        if path is None:
            return None
        stored = read_state(path).get(_TOLD_KEY)
        known = {int(level) for level in LadderLevel}
        if not isinstance(stored, int) or stored not in known:
            return None
        self._told[key] = LadderLevel(stored)
        return self._told[key]

    def _persist(self, session_id: str | None, pool: Pool, data: dict[str, object]) -> None:
        path = self._state_file(session_id, pool)
        if path is not None:
            write_state(path, data)

    def _state_file(self, session_id: str | None, pool: Pool) -> Path | None:
        if not session_id or self._untracked is None:
            return None
        untracked = self._untracked()
        if untracked is None:
            return None
        return state_path(untracked, session_id, _THROTTLE_STATE_KIND, pool.value)


@dataclass(frozen=True)
class PoolPressure:
    """One pool at or above the warn level."""

    pool: Pool
    count: int
    base: int
    level: LadderLevel
    work: tuple[WorkGroup, ...]
    #: Creation is actually refused at the block point (the pool's mode is ``block``).
    refuses: bool = True
    #: A ``block`` merged pool that does not refuse yet: the open pool is within its cap.
    held_by_open_pool: bool = False
    #: The pool's stale members (a park past its max age, a merged branch neither
    #: deleted nor kept). In ``block`` mode one stale member puts the pool at the block
    #: level whatever its count, as the creation report refuses on it (GitHub #1010).
    stale: tuple[str, ...] = ()


def _pool_section_mode_and_ladder(
    config: BranchesConfig, pool: Pool
) -> tuple[str, BranchLadderConfig]:
    if pool == Pool.OPEN:
        return config.wip.mode, config.wip.ladder
    section = config.parked if pool == Pool.PARKED else config.merged
    return section.mode, section.ladder


@dataclass(frozen=True)
class PoolReading:
    """The outcome of one read of the pools: the pressures, or that it could not be read."""

    pressures: tuple[PoolPressure, ...] = ()
    #: The read failed; ``pressures`` is empty and the caller degrades to silence.
    unreadable: bool = False


def try_pool_pressures(repo: Path, config: BranchesConfig, labels: Labels) -> PoolReading:
    """Every pool at or above its warn level, flagged ``unreadable`` when the read failed.

    The ladder is context only and must never deny anything, so ANY failure of the
    read (a git timeout, a park-record error, an unexpected exception) is logged
    and reported as an unreadable reading: the caller degrades to silence. A pool
    whose ``mode`` is ``off`` is not counted, as in the creation guard.
    """
    try:
        reading = read_pools(repo, config, labels=labels)
        # The merged pool refuses only while the open pool is over its cap, as in the
        # creation report (Plan 00656 R3, GitHub #1003).
        open_over = open_pool_over_cap(config, reading.counts.get(Pool.OPEN, 0))
        found: list[PoolPressure] = []
        for pool, work in reading.groups.items():
            mode, thresholds = _pool_section_mode_and_ladder(config, pool)
            if mode == "off":
                continue
            base = pool_base(config, pool)
            # The guard's own count: a stack of dependent branches counts once.
            count = reading.counts[pool]
            level = ladder_level(count, base, thresholds)
            held = pool == Pool.MERGED and mode == "block" and not open_over
            stale = reading.stale.get(pool, ())
            # A stale member refuses creation whatever the count, as in the creation
            # report; a held merged pool refuses nothing, so its staleness says nothing
            # (a merged branch is stale from day 0 until it is kept or deleted).
            if stale and mode == "block" and not held:
                level = LadderLevel.BLOCK
            if level != LadderLevel.NONE:
                found.append(
                    PoolPressure(
                        pool,
                        count,
                        base,
                        level,
                        tuple(work),
                        refuses=mode == "block" and not held,
                        held_by_open_pool=held,
                        stale=stale,
                    )
                )
    except Exception as exc:  # advisory only: no failure of the read may become a deny
        log_and_continue(
            logger,
            exc,
            reason="the ladder is advisory: a repository that cannot be read gets no warning, "
            "and the creation guard reports its own failure",
            level=logging.DEBUG,
        )
        return PoolReading(unreadable=True)
    return PoolReading(pressures=tuple(found))


def pool_pressures(repo: Path, config: BranchesConfig, labels: Labels) -> list[PoolPressure]:
    """Every pool at or above its warn level; empty when the pools cannot be read."""
    return list(try_pool_pressures(repo, config, labels).pressures)


# --- wording --------------------------------------------------------------------------


_HEADLINES: Final[dict[LadderLevel, str]] = {
    LadderLevel.WARN: "WARNING",
    LadderLevel.STRONG: "STRONG WARNING",
    LadderLevel.VERY_STRONG: "VERY STRONG WARNING",
}
_AT_LIMIT_REFUSING: Final[str] = "AT THE LIMIT (a new branch is refused)"
#: A pool in ``mode: warn`` reaches its limit without ever refusing creation.
_AT_LIMIT_WARNING_ONLY: Final[str] = "AT THE LIMIT (this pool's mode is warn: creation goes ahead)"
#: A ``block`` merged pool past its cap refuses only while the open pool is over its own.
_AT_LIMIT_HELD: Final[str] = (
    "AT THE LIMIT (creation still goes ahead: this pool refuses only while the open pool "
    "is over its cap)"
)


_STALE_REFUSING: Final[str] = "HOLDS A STALE BRANCH (a new branch is refused)"


def _under_cap_but_stale(pressure: PoolPressure) -> bool:
    """At the block level only because a stale member refuses: the count is under the cap."""
    return bool(pressure.stale) and pressure.refuses and pressure.count < pressure.base


def _headline(pressure: PoolPressure) -> str:
    if pressure.level != LadderLevel.BLOCK:
        return _HEADLINES[pressure.level]
    if _under_cap_but_stale(pressure):
        return _STALE_REFUSING
    if pressure.refuses:
        return _AT_LIMIT_REFUSING
    return _AT_LIMIT_HELD if pressure.held_by_open_pool else _AT_LIMIT_WARNING_ONLY


def _pr_of(work: WorkGroup, prs: Mapping[str, HandedPr]) -> HandedPr | None:
    """The open pull request ``work`` is the head of."""
    return next((prs[name] for name in (work.name, *sorted(work.names)) if name in prs), None)


def _first_to_close(pressure: PoolPressure, prs: Mapping[str, HandedPr]) -> WorkGroup:
    """The branch to finish or remove first.

    A branch in review waits for its pull request, so one without comes before it (#845).
    From the strong level up, the oldest comes first. Only a branch the live default
    holds by ancestry is in the merged pool; a patch-equivalent or content-preserved
    branch is open work, so every branch of the open pool is unfinished.
    At warn the cheapest to close comes first, as the deny list orders them.
    """
    work = tuple(w for w in pressure.work if _pr_of(w, prs) is None) or pressure.work
    # A stale member is what refuses creation, so it is the one to close first.
    stale = [w for w in work if w.name in pressure.stale]
    if stale:
        return min(stale, key=lambda w: (w.committed, w.name))
    if pressure.level >= LadderLevel.STRONG:
        return min(work, key=lambda w: (w.committed, w.name))
    return min(work, key=lambda w: (work_rank(w), w.committed, w.name))


def _command(pressure: PoolPressure, work: WorkGroup, prs: Mapping[str, HandedPr]) -> str:
    in_review = _pr_of(work, prs)
    if in_review is not None:
        return f"merge pull request #{in_review.number} (into {in_review.base})"
    park = daemon_cli_command_for_docs("branch-park")
    if pressure.pool == Pool.MERGED:
        return sweep_clean_command(remote=any(w.on_remote for w in pressure.work))
    if pressure.pool == Pool.PARKED:
        return f"{park} {work.name} --clear (local for an unpublished branch), then merge it"
    return str(work.label.get("action") or f"{park} {work.name} --reason ...")


def _exit_advice(pool: Pool) -> str:
    """How a branch leaves ``pool``: each pool is left a different way."""
    if pool == Pool.MERGED:
        keep = daemon_cli_command_for_docs("branch-keep")
        return (
            "A merged branch leaves the pool by being deleted (the sweep above deletes only "
            "what its proof shows loses nothing; a merged branch whose worktree holds caches "
            f"or scratch goes with `{whole_reap_command()}`) "
            f"or kept on purpose with `{keep} <name> --reason ...`."
        )
    if pool == Pool.PARKED:
        return (
            "A parked branch leaves the pool by clearing its park and merging it; a park is "
            "a short, bounded pause, not a place to leave work."
        )
    return (
        "A branch leaves the pool by being merged or, only when it holds no value, "
        "through the no-value verdict route of Plan 00620 once it ships "
        f"(your own assertion never counts); {POOL_PARK_CLAUSE}. Note that "
        f"{POOL_DETACHED_CLAUSE}."
    )


def _in_review_line(pressure: PoolPressure, prs: Mapping[str, HandedPr]) -> str | None:
    """Which branches of the pool wait for a pull request, or None when none does."""
    waiting = [(work.name, pr) for work in pressure.work if (pr := _pr_of(work, prs)) is not None]
    if not waiting:
        return None
    named = ", ".join(
        f"{name} (#{pr.number} into {pr.base})" for name, pr in waiting[:_MOST_IN_REVIEW]
    )
    more = len(waiting) - _MOST_IN_REVIEW
    rest = f" and {more} more" if more > 0 else ""
    return (
        f"  In review: {named}{rest}. The place of such a branch is free once its work is in "
        "the default branch or a declared integration line; a merge into another branch does "
        "not free it."
    )


def pressure_lines(
    pressure: PoolPressure, *, now: float, prs: Mapping[str, HandedPr] | None = None
) -> list[str]:
    """The few lines for one pool: its count against the block point, one branch, one command.

    ``prs`` are the open pull requests by head branch; only the open pool is worded by them.
    """
    prs = prs if prs is not None and pressure.pool == Pool.OPEN else {}
    percent = pressure.count * 100 // pressure.base
    point = (
        "the point where creating a branch is refused" if pressure.refuses else "the pool's limit"
    )
    first = _first_to_close(pressure, prs)
    age = max(0, int((now - first.committed) // _SECONDS_PER_DAY))
    if _under_cap_but_stale(pressure):
        detail = (
            f"holds {len(pressure.stale)} stale of {pressure.count} ({pressure.count} of "
            f"{pressure.base}: one stale branch refuses whatever the count)."
        )
    else:
        detail = f"holds {pressure.count} of {pressure.base} ({percent}% of {point})."
    lines = [
        f"{_ICON}  BRANCH POOL {_headline(pressure)}: the {pressure.pool.value} pool {detail}",
        f"  Finish or remove first: {first.name} ({age}d old) -> {_command(pressure, first, prs)}",
    ]
    in_review = _in_review_line(pressure, prs)
    if in_review is not None:
        lines.append(in_review)
    if pressure.level >= LadderLevel.STRONG:
        lines.append(f"  {_exit_advice(pressure.pool)}")
    preflight = daemon_cli_command_for_docs("branch-preflight")
    lines.append(f"  Every branch and its fix: `{preflight}`.")
    return lines


# --- the surfaces' shared entry point ---------------------------------------------------


class PressureCache:
    """One recent reading of the pools per repository, so every-call surfaces stay cheap.

    A reading that failed is kept too, for ``failure_ttl``: a host whose git is
    timing out is not asked again on every tool call.
    """

    def __init__(
        self, ttl: float = PRESSURE_CACHE_SECONDS, failure_ttl: float = FAILURE_CACHE_SECONDS
    ) -> None:
        self._ttl = ttl
        self._failure_ttl = failure_ttl
        self._entries: dict[
            tuple[str, str], tuple[float, float, PoolReading, list[PoolPressure]]
        ] = {}

    def get(
        self,
        repo: Path,
        config: BranchesConfig,
        labels: Labels,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> list[PoolPressure]:
        """The pressures of ``repo``, read afresh once the last reading has expired."""
        self.reading(repo, config, labels, clock=clock)
        return self._entries[(str(repo), config.model_dump_json())][3]

    def reading(
        self,
        repo: Path,
        config: BranchesConfig,
        labels: Labels,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> PoolReading:
        """The whole reading of ``repo``, ``unreadable`` included, cached as :meth:`get` is."""
        key = (str(repo), config.model_dump_json())
        stamp = clock()
        cached = self._entries.get(key)
        if cached is not None and stamp - cached[0] < cached[1]:
            return cached[2]
        reading = try_pool_pressures(repo, config, labels)
        ttl = self._failure_ttl if reading.unreadable else self._ttl
        self._entries[key] = (stamp, ttl, reading, list(reading.pressures))
        return reading


def _daemon_untracked() -> Path | None:
    """The daemon's untracked directory, or None without a project context (memory only)."""
    from claude_code_hooks_daemon.core.project_context import ProjectContext

    # daemon_untracked_dir fails only when no context is initialised, so asking first
    # leaves no error to catch.
    if not ProjectContext.is_initialized():
        logger.debug("No project context: the ladder throttle keeps its record in memory")
        return None
    return ProjectContext.daemon_untracked_dir()


#: What each session has been told, kept on disk so a daemon restart does not repeat it.
SESSION_THROTTLE: Final[LadderThrottle] = LadderThrottle(untracked=_daemon_untracked)
#: The reading the every-call advisories share.
PRESSURE_CACHE: Final[PressureCache] = PressureCache()


def ladder_notice(
    repo: Path,
    config: BranchesConfig,
    *,
    session_id: str | None,
    throttle: LadderThrottle | None,
    cache: PressureCache | None = None,
    now: float | None = None,
) -> list[str]:
    """The ladder lines due now. ``throttle`` None shows every level (session start, stop).

    The ordering labels are the session-start snapshot under ``repo``, as the
    creation guard reads them. Context only, so it cannot fail: any error reading
    the pools or the labels yields no lines (silence), never an exception that a
    caller, or the handler chain in strict mode, could turn into a deny.
    """
    return ladder_notice_keyed(
        repo, config, session_id=session_id, throttle=throttle, cache=cache, now=now
    )[0]


def ladder_notice_keyed(
    repo: Path,
    config: BranchesConfig,
    *,
    session_id: str | None,
    throttle: LadderThrottle | None,
    cache: PressureCache | None = None,
    now: float | None = None,
) -> tuple[list[str], list[str]]:
    """:func:`ladder_notice`'s lines, and one ``pool:LEVEL`` key per pool they speak for.

    The lines carry the pool count, the percentage and branch ages, which move with
    every branch any seat opens and every day that passes; the keys move only when a
    pool crosses a level. A caller that says the ladder once per change (the Stop gate,
    #391) compares the keys, so a count change within one level says nothing.
    """
    if config.single_branch:
        # Plan 00654: a single-branch repository has no branch pools to fill.
        return [], []
    try:
        labels = read_labels(repo / LABELS_RELATIVE_PATH)
        reading = (
            cache.reading(repo, config, labels)
            if cache
            else try_pool_pressures(repo, config, labels)
        )
        moment = time.time() if now is None else now
        lines: list[str] = []
        keys: list[str] = []
        if throttle is not None and not reading.unreadable:
            # #391: only a pass that READ the pools may say a pool fell below warn; a
            # failed read says nothing, so it cannot re-arm the whole ladder.
            pressing = {pressure.pool for pressure in reading.pressures}
            for pool in Pool:
                if pool not in pressing:
                    throttle.clear(session_id, pool)
        prs = recorded_open_prs(now=moment)
        for pressure in reading.pressures:
            if throttle is None or throttle.should_show(session_id, pressure.pool, pressure.level):
                lines.extend(pressure_lines(pressure, now=moment, prs=prs))
                keys.append(f"{pressure.pool.value}:{pressure.level.name}")
    except Exception as exc:  # advisory only: the ladder must never deny or hide a decision
        log_and_continue(
            logger,
            exc,
            reason="the ladder is context only: a failure to build it is silence, not a deny",
            level=logging.WARNING,
        )
        return [], []
    return lines, keys
