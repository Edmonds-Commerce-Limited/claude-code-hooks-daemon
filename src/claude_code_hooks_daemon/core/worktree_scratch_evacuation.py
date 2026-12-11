"""Whether a worktree's scratch may be evacuated before the worktree is reaped (Plan 00627 Task 6.2).

Evacuation archives every entry of a linked worktree's scratch root into the
main checkout's store, so ``worktree-reap --reap`` can then remove the
worktree. It ignores the TTL, so it is all or nothing: this gate decides on
one complete classification, BEFORE the question is asked and before anything
is packed, and one entry it cannot clear refuses the whole worktree.

A session directory (``s-*``) is a container, never an entry: its children are
judged, walked and consented to exactly as root-level entries are (one gate, one
apply path), and the evacuation makes the same-named session directory in the
main checkout first so every child's archive restores there once the worktree
is gone (Plan 00646 Task 2.7). A keep marker on the session directory, or a
session-named name that is not a plain directory (a link, a file, a
repository), still refuses the worktree.

An entry passes when its walk is complete and it is either due with an
actionable, REFERENCED or STUCK verdict (or LIVE only through its session
directory's hold), or not due and held by its age alone (``ttl_hold`` set: LIVE
because young, never because something uses it) and QUIET: nothing in it has
changed for ``quiet_minutes`` (``branches.evacuation_quiet_minutes``). A young
entry may then hold any of those verdicts underneath. A REFERENCED or STUCK
entry (old or young) is archived into a never-expiring archive: STUCK is decided
before KEPT and PROTECTED, so it may hide either, and only an archive that never
expires loses nothing whatever it hides. KEPT and PROTECTED still block, and so
does an entry in use (LIVE with no ``ttl_hold``, not held by its session alone),
whatever its age (Plan 00646 Task 2.9, N824). A session's hold is released only
when every hold of the session is LIVE; the caller first refuses on unknown
liveness and re-reads every session's hold with live signals only (N846). It must also have a
readable birth stamp (the consent binds a not-due entry to its inode, fix A)
and hold no inode another user owns (fix B). Every other row is a blocker
named with its verdict.
"""

from __future__ import annotations

import logging
import os
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from claude_code_hooks_daemon.constants import Timeout
from claude_code_hooks_daemon.core.scratch_archive_apply import (
    ACTIONABLE,
    Pressure,
    consent_to,
)
from claude_code_hooks_daemon.core.scratch_archive_claim import (
    DEFAULT_MAX_DEPTH,
    WalkRefused,
    bounded_names,
    open_dir,
    walk_tree,
)
from claude_code_hooks_daemon.core.scratch_archive_pack import (
    PackRefused,
    members_of,
    refuse_unrestorable,
)
from claude_code_hooks_daemon.core.scratch_session import (
    MANIFEST_NAME,
    is_session_dir_name,
    read_manifest_reading,
)
from claude_code_hooks_daemon.core.scratch_sweep import (
    EntryRow,
    SweepReport,
    container_file,
    pending_verdict,
)
from claude_code_hooks_daemon.core.scratch_verdict import Verdict, keep_marker_present
from claude_code_hooks_daemon.utils.birth_time import birth_stamp
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue

_LOG = logging.getLogger(__name__)

SESSION_BLOCKER = (
    "{name}: a session-named entry that is not a plain session directory (a link, a file "
    "or a repository): it cannot be judged child by child; move its notes into a tracked file or a plan "
    "journal entry (`CLAUDE/Plan/mkplan.bash --journal`), remove it from the worktree, then run worktree-reap again"
)
BAD_MANIFEST_BLOCKER = (
    "{name}: the session manifest is unreadable or invalid ({problem}): once its children "
    "are archived the directory could never be removed, so nothing is archived; a human "
    "repairs or deletes the manifest by hand"
)
KEPT_SESSION_BLOCKER = "{name}: the session directory holds a keep marker"
NOT_LISTED = "{name}: not listed by the classification"
NO_BIRTH_STAMP = "{name}: no birth stamp"
QUIET_BLOCKER = (
    "{name}: LIVE (not yet due): changed {idle:.0f} minute(s) ago, inside the {window}-minute "
    "quiet window (branches.evacuation_quiet_minutes)"
)
_SECONDS_PER_MINUTE = float(Timeout.SECONDS_PER_MINUTE)
#: What an entry may hold underneath and still be evacuated (a young one also once quiet).
#: STUCK is the sweep not deciding, and may hide KEPT or PROTECTED: it is archived
#: never-expiring, so for a merged branch nothing is lost (N846). The live signals are
#: read by the caller. A row LIVE only by its session's hold (``held_by_container``)
#: also passes, the caller re-reading that hold with live signals.
_EVACUABLE_MERGED = ACTIONABLE | {Verdict.REFERENCED, Verdict.STUCK}


@dataclass(frozen=True)
class EvacuationGate:
    """The gate's decision on one report: blockers, or the consent the run is bound to."""

    blockers: tuple[str, ...]
    #: Bound to the not-due entries the report lists; None whenever anything blocks.
    consent: Pressure | None
    entries: int
    not_due: int
    #: ``(verdict, count)`` of the verdict each entry would be archived under, sorted.
    by_verdict: tuple[tuple[str, int], ...]
    #: The session directories whose children are archived (empty when anything blocks).
    sessions: tuple[str, ...] = ()


def evacuation_consent(
    report: SweepReport, ttl_hours: float, quiet_minutes: float = 0
) -> Pressure | None:
    """Consent to every quiet not-due entry of ``report`` as it stands now, bound to its inode.

    The quiet window is the consent's ``idle_hours``, so the run's own fresh
    classification applies it again to each entry before it is packed.
    """
    return consent_to(
        report,
        Pressure(
            idle_hours=quiet_minutes / Timeout.MINUTES_PER_HOUR,
            ttl_hours=ttl_hours,
            evacuating=True,
        ),
    )


def evacuation_gate(
    report: SweepReport,
    *,
    ttl_hours: float,
    max_inodes: int,
    max_depth: int = DEFAULT_MAX_DEPTH,
    quiet_minutes: float = 0,
) -> EvacuationGate:
    """Decide on ``report`` whether every entry of its root may be evacuated.

    ``quiet_minutes`` is how long a young entry must have been unchanged.
    """
    blockers = _report_blockers(report, quiet_minutes)
    if not blockers:
        blockers = [
            reason
            for part in (report, *report.sessions)
            for reason in _inode_blockers(part, max_inodes=max_inodes, max_depth=max_depth)
        ]
    consent: Pressure | None = None
    if not blockers:
        consent = evacuation_consent(report, ttl_hours, quiet_minutes)
        blockers = _unconsented(report, consent)
    rows = judged_rows(report)
    counts = Counter(pending_verdict(row).value for row in rows)
    return EvacuationGate(
        blockers=tuple(blockers),
        consent=None if blockers else consent,
        entries=len(rows),
        not_due=sum(1 for row in rows if not row.due),
        by_verdict=tuple(sorted(counts.items())),
        sessions=() if blockers else tuple(sorted(session_names(report))),
    )


def session_names(report: SweepReport) -> frozenset[str]:
    """The session directories the classification split into sub-reports."""
    return frozenset(Path(sub.root).name for sub in report.sessions)


def judged_rows(report: SweepReport) -> list[EntryRow]:
    """Every entry the run archives: root rows other than session containers, and session children."""
    split = session_names(report)
    return [row for row in report.rows if row.name not in split] + [
        row for sub in report.sessions for row in sub.rows
    ]


def _report_blockers(report: SweepReport, quiet_minutes: float) -> list[str]:
    """What the classification alone refuses: incompleteness, sessions, a holding row."""
    if not report.complete:
        return [f"classification incomplete: {'; '.join(report.incomplete_reasons)}"]
    blockers = [
        KEPT_SESSION_BLOCKER.format(name=Path(sub.root).name)
        for sub in report.sessions
        if keep_marker_present(Path(sub.root))
    ]
    blockers.extend(
        BAD_MANIFEST_BLOCKER.format(name=Path(sub.root).name, problem=reading.problem)
        for sub in report.sessions
        if os.path.lexists(Path(sub.root) / MANIFEST_NAME)
        and (reading := read_manifest_reading(Path(sub.root))).manifest is None
    )
    for row in judged_rows(report):
        reason = _row_blocker(row, quiet_minutes)
        if reason and reason not in blockers:
            blockers.append(reason)
    return blockers


def _holding(row: EntryRow) -> str:
    """``name: VERDICT``, followed by the row's first reason when it has one."""
    line = f"{row.name}: {row.verdict.value}"
    return f"{line} ({row.reasons[0]})" if row.reasons else line


def _row_blocker(row: EntryRow, quiet_minutes: float) -> str:
    """Why ``row`` refuses the worktree, or "" when it may be evacuated."""
    if is_session_dir_name(row.name):
        return SESSION_BLOCKER.format(name=row.name)
    if not row.walk_complete:
        return f"{row.name}: walk incomplete"
    if row.due:
        held = row.verdict is Verdict.LIVE and row.held_by_container
        return "" if held or row.verdict in _EVACUABLE_MERGED else _holding(row)
    if row.ttl_hold is None:
        # LIVE because something uses it (a process, an open file, a recorded
        # command, the minimum age): age never releases it.
        return _holding(row)
    session_held = row.ttl_hold is Verdict.LIVE and row.held_by_container
    if not session_held and row.ttl_hold not in _EVACUABLE_MERGED:
        return f"{row.name}: {row.ttl_hold.value} (not yet due)"
    if row.idle_for() < quiet_minutes * _SECONDS_PER_MINUTE:
        return QUIET_BLOCKER.format(
            name=row.name, idle=row.idle_for() / _SECONDS_PER_MINUTE, window=f"{quiet_minutes:g}"
        )
    return ""


def _inode_blockers(report: SweepReport, *, max_inodes: int, max_depth: int) -> list[str]:
    """Every name on disk listed, each birth stamp readable, no foreign inode: before any pack.

    ``report`` is the root or one session directory's sub-report. A name the
    classification did not list (a skipped protected name, a leftover claim, a
    keep marker) was never judged, so it refuses the worktree; a session
    directory's own manifest and keep marker are not entries (the marker is a
    blocker of its own). A session container row at the root is not walked here:
    its children are, in their own sub-report.
    """
    try:
        root_fd = open_dir(Path(report.root))
    except OSError as exc:
        log_and_continue(_LOG, exc, reason=f"{report.root}: not opened, nothing evacuated")
        return [f"{report.root}: could not be opened"]
    try:
        try:
            on_disk = bounded_names(root_fd, max_inodes)
        except WalkRefused as exc:
            log_and_continue(_LOG, exc, reason=f"{report.root}: not listed, nothing evacuated")
            return [f"{report.root}: could not be listed"]
        listed = {row.name for row in report.rows}
        inside = report.identity is not None
        unlisted = [
            NOT_LISTED.format(name=name)
            for name in sorted(set(on_disk) - listed)
            if not (inside and container_file(name))
        ]
        split = session_names(report)
        return unlisted + [
            reason
            for row in report.rows
            if row.name not in split
            if (reason := _entry_blocker(root_fd, row.name, max_inodes, max_depth))
        ]
    finally:
        os.close(root_fd)


def _entry_blocker(root_fd: int, name: str, max_inodes: int, max_depth: int) -> str:
    try:
        stamp = birth_stamp(root_fd, name)
    except OSError as exc:
        log_and_continue(_LOG, exc, reason=f"{name!r}: birth stamp unreadable, not evacuated")
        return NO_BIRTH_STAMP.format(name=name)
    if stamp is None:
        return NO_BIRTH_STAMP.format(name=name)
    try:
        listing = walk_tree(root_fd, name, max_inodes=max_inodes, max_depth=max_depth)
        refuse_unrestorable(listing, name)
        # A special root is refused by pack: said here, before anything is archived.
        members_of(listing, name)
    except PackRefused as exc:
        return f"{name}: {exc}"
    except (WalkRefused, OSError) as exc:
        log_and_continue(_LOG, exc, reason=f"{name!r} cannot be walked, not evacuated")
        return f"{name}: cannot be walked"
    return ""


def _unconsented(report: SweepReport, consent: Pressure | None) -> list[str]:
    """A not-due entry the consent could not bind (its stamp unreadable now) is a blocker."""
    bound = consent.consented if consent is not None and consent.consented else frozenset()
    split = session_names(report)
    return [
        NO_BIRTH_STAMP.format(name=row.name)
        for part in (report, *report.sessions)
        for row in part.rows
        if not row.due
        and not (part is report and row.name in split)
        and str(Path(part.root) / row.name) not in bound
    ]
