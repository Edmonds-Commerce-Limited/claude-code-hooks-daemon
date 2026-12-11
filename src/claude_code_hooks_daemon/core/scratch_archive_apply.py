"""Apply the scratch sweep: archive, verify, record, then remove (Plan 00627 Task 3.8).

DESIGN.md section 5.2. One run, under the store lock, in this order:

1. Staging directories a crashed restore left are reclaimed.
2. Every leftover ``.sweeping-`` claim is resumed (finished or renamed back).
3. Every other entry is fingerprinted BEFORE it is classified, so a change made
   while classification runs is caught at the claim.
4. The classification is taken fresh, inside this call (a report is never an
   input). An incomplete report claims nothing new, except that an entry whose
   walk did not finish only defers itself (issue #608): it is never claimed, and
   the others are judged as usual.
5. Only a due DISPOSABLE or UNCERTAIN entry is claimed; the claim re-checks
   the fingerprint, a fresh liveness reading and a fresh reference reading.
6. It is packed and verified, its record appended, and the claimed tree is
   removed by :mod:`~claude_code_hooks_daemon.core.scratch_archive_remove`,
   the only module that deletes from a scratch root. This module calls no
   deleting primitive at all.
7. Unfinished adoptions are reported, not finished.
8. Expiry runs LAST, holding any archive whose entry still has a ``.sweeping-``
   tree (a partly removed tree whose archive is the only copy) or that a
   tracked file still names.

REFERENCED, STUCK, PROTECTED and LIVE entries are never touched; that REFERENCED
is not archived diverges from DESIGN 5.2 (recorded in DESIGN section 13). The one
exception is a worktree evacuation of a merged branch (``Pressure.evacuating``),
which also archives a REFERENCED or STUCK entry, old or young, into a never-expiring
archive, and one LIVE only through its session directory's hold under the UNCERTAIN
retention (N846); the claim's fresh liveness reading still refuses one in use. STUCK
never expires because the verdict ladder decides it before KEPT and PROTECTED: what
it hides is unknown, so only an archive that is never removed loses nothing.
"""

from __future__ import annotations

import dataclasses
import logging
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Final, Protocol

from claude_code_hooks_daemon.config.models import ScratchCapsConfig
from claude_code_hooks_daemon.constants import Timeout
from claude_code_hooks_daemon.core.scratch_archive import (
    AdoptEvent,
    ArchiveRecord,
    ArchiveStore,
    StoreAudit,
    StoreRefused,
    new_archive_id,
)
from claude_code_hooks_daemon.core.scratch_archive_adopt import unfinished_adoptions
from claude_code_hooks_daemon.core.scratch_archive_claim import (
    CLAIM_PREFIX,
    DEFAULT_MAX_DEPTH,
    Claimed,
    ClaimRefused,
    ClaimStuck,
    Fingerprint,
    RenamedBack,
    WalkRefused,
    bounded_names,
    claim,
    fingerprint_of,
    open_dir,
    release,
    walk_tree,
)
from claude_code_hooks_daemon.core.scratch_archive_expire import (
    ExpiryOutcome,
    ExpiryRefused,
    expire_due,
    expired_ids,
)
from claude_code_hooks_daemon.core.scratch_archive_pack import (
    PackRefused,
    PackResult,
    TarTool,
    pack,
    refuse_unrestorable,
)
from claude_code_hooks_daemon.core.scratch_archive_remove import (
    RemoveRefused,
    Resumed,
    record_claim,
    remove_claimed,
    resume_claimed,
)
from claude_code_hooks_daemon.core.scratch_archive_restore import Reclaimed, reclaim_staging
from claude_code_hooks_daemon.core.scratch_caps import CapLevel
from claude_code_hooks_daemon.core.scratch_session import (
    is_session_dir_name,
    remove_empty_session_dir,
)
from claude_code_hooks_daemon.core.scratch_sweep import (
    EntryRow,
    SweepReport,
    blocking_reasons,
    pending_verdict,
    unwalked_rows,
)
from claude_code_hooks_daemon.core.scratch_verdict import Verdict, keep_marker_present
from claude_code_hooks_daemon.utils.birth_time import BirthStamp, birth_stamp
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue

_LOG = logging.getLogger(__name__)

#: The root a worktree evacuation records the loose files of a merged worktree's
#: ``untracked/`` under (N851); ``scratch-sweep --root untracked restore`` puts one back.
LOOSE_ROOT: Final[str] = "untracked"

#: The only verdicts an apply run acts on, and only when the entry is due.
ACTIONABLE = frozenset({Verdict.DISPOSABLE, Verdict.UNCERTAIN})

#: What a worktree evacuation archives into a never-expiring archive (null ``expires_at``).
#: REFERENCED: a tracked file cites it. STUCK: the sweep could not decide, and its rung
#: comes before KEPT and PROTECTED, so it may hide either (N846).
_NEVER_EXPIRING_ON_EVACUATION = frozenset({Verdict.REFERENCED, Verdict.STUCK})

#: Step names passed to ``after_step`` (the crash-test seam).
STEP_CLAIM = "claim"
STEP_PACK = "pack"
STEP_APPEND = "append"

RESTORE_COMMAND = "hooks-daemon scratch-sweep restore {archive_id}"

#: The :class:`EntryOutcome` outcome of an entry packed, recorded and removed.
OUTCOME_ARCHIVED = "archived"


class WorktreeReleaser(Protocol):
    """What the apply step needs to release the worktrees of an archived entry."""

    def mark(self, worktree: Path) -> None:
        """Prove ``worktree`` (still on disk) belongs to this side, before it is archived."""

    def prune(self) -> str:
        """Drop the stale records after the trees are gone; returns a note."""
        ...


@dataclass(frozen=True)
class ApplyFacts:
    """Sources of fresh facts; each is CALLED inside the run, never cached across runs.

    ``entry_live(name)`` must check both ``<root>/<name>`` and
    ``<root>/.sweeping-<name>`` (after the claim's rename a process inside has
    its working directory under the claimed name). ``referenced(name)`` is True
    when a tracked file names the entry or that cannot be known. Either raising
    counts as "not safe".
    """

    classify: Callable[[], SweepReport]
    entry_live: Callable[[str], bool]
    referenced: Callable[[str], bool]
    #: Called just before the post-rename liveness check: drops any shared process
    #: reading, so that check always reads the process table fresh.
    discard_shared_reading: Callable[[], None] = lambda: None
    #: ``referenced(name)`` for the project's ``untracked/`` itself, where a worktree
    #: evacuation records the loose files it archives (:data:`LOOSE_ROOT`). Expiry
    #: judges those records by it; None: they are held, as any record of another root.
    loose_referenced: Callable[[str], bool] | None = None


@dataclass(frozen=True)
class Pressure:
    """Pressure mode (DESIGN.md section 8): only set while a cap is at block.

    An entry not yet due is also packed when its verdict is actionable and it
    has been idle ``idle_hours``; its archive expires no sooner than the time
    its TTL had left plus its verdict's retention. Every other safety rule
    (complete classification, fresh liveness and references, the claim) is
    unchanged.
    """

    idle_hours: float
    #: The root's TTL, from which the time an entry had left is computed.
    ttl_hours: float
    #: Paths (``<report root>/<name>``) the human consented to (:func:`consent_to`);
    #: a not-due entry outside it is never packed. None: not bound, so no not-due
    #: entry is packed at all (an unbound Pressure restricts to nothing).
    consented: frozenset[str] | None = None
    #: ``(path, birth stamp)`` of each consented entry: the run packs a not-due
    #: entry only while its name still holds that very inode (device, inode, birth).
    identities: frozenset[tuple[str, BirthStamp]] = frozenset()
    #: True only for a worktree evacuation of a merged branch (Plan 00646 Task 2.9):
    #: ``idle_hours`` is then the quiet window, a young entry a tracked file names
    #: (``ttl_hold`` REFERENCED) is a candidate too, and a young entry is archived
    #: under at least the UNCERTAIN retention. A REFERENCED entry, old or young, is
    #: archived as REFERENCED with a null ``expires_at`` (never expires). Never set
    #: for ``scratch-sweep --apply``.
    evacuating: bool = False


def pressure_for(
    level: CapLevel, caps: ScratchCapsConfig, ttl_hours: float | None
) -> Pressure | None:
    """Pressure mode for a run: only at block, only when the caps enforce, only with a finite TTL.

    ``mode: advise`` reports a level of block but never enforces it, so it never
    widens what a run packs either.
    """
    if caps.mode != "block" or level < CapLevel.BLOCK or ttl_hours is None:
        return None
    return Pressure(
        idle_hours=caps.pressure_idle_minutes / Timeout.MINUTES_PER_HOUR, ttl_hours=ttl_hours
    )


def _pressured_paths(report: SweepReport, pressure: Pressure | None) -> frozenset[str]:
    """``<root>/<name>`` of every entry, root and session children, ``pressure`` adds."""
    return frozenset(
        _entry_key(part.root, row.name)
        for part in (report, *report.sessions)
        for row in part.rows
        if row.walk_complete and _candidate(row, pressure)
    )


def pressured_count(report: SweepReport, pressure: Pressure | None) -> int:
    """How many entries, root and session children, ``pressure`` adds beyond the due ones.

    Bound (:func:`consent_to`), only the consented ones count, so the question
    never names an entry the run could not pack.
    """
    paths = _pressured_paths(report, pressure)
    if pressure is not None and pressure.consented is not None:
        paths &= pressure.consented
    return len(paths)


def consent_to(report: SweepReport, pressure: Pressure | None) -> Pressure | None:
    """``pressure`` bound to the entries ``report`` counts, so a run never packs more.

    The ``--apply`` question names :func:`pressured_count` of the same report;
    an entry that turns idle, or appears, while the question waits is not in
    the set, so the run can only pack fewer than the human agreed to. Each
    entry is bound by its birth stamp as read now; one whose stamp cannot be
    read (no birth time, an error, a session directory that is no longer the
    one listed) is left out, so it is never packed early (fail closed).
    """
    if pressure is None:
        return None
    candidates = _pressured_paths(report, pressure)
    identities = frozenset(
        pair for part in (report, *report.sessions) for pair in _stamps(part, candidates)
    )
    return dataclasses.replace(
        pressure,
        consented=frozenset(key for key, _ in identities),
        identities=identities,
    )


def _stamps(part: SweepReport, candidates: frozenset[str]) -> list[tuple[str, BirthStamp]]:
    """``(key, birth stamp)`` of each of ``part``'s rows in ``candidates`` whose stamp is readable."""
    wanted = [row.name for row in part.rows if _entry_key(part.root, row.name) in candidates]
    if not wanted:
        return []
    try:
        fd = open_dir(Path(part.root))
    except OSError as exc:
        log_and_continue(_LOG, exc, reason=f"{part.root}: not opened, nothing in it consented")
        return []
    try:
        if part.identity is not None:
            info = os.fstat(fd)
            if (info.st_dev, info.st_ino) != part.identity:
                return []
        found: list[tuple[str, BirthStamp]] = []
        for name in wanted:
            try:
                stamp = birth_stamp(fd, name)
            except OSError as exc:
                log_and_continue(
                    _LOG, exc, reason=f"{name!r}: birth stamp unreadable, not consented"
                )
                continue
            if stamp is not None:
                found.append((_entry_key(part.root, name), stamp))
        return found
    finally:
        os.close(fd)


def _consent_holds(root_fd: int, settings: ApplySettings, name: str) -> bool:
    """``name`` still holds the inode the human consented to: device, inode and birth."""
    pressure = settings.pressure
    if pressure is None:
        return False
    try:
        stamp = birth_stamp(root_fd, name)
    except OSError as exc:
        log_and_continue(_LOG, exc, reason=f"{name!r}: birth stamp unreadable, not packed early")
        return False
    return stamp is not None and (_entry_key(settings.root, name), stamp) in pressure.identities


def _entry_key(root: str | Path, name: str) -> str:
    return str(Path(root) / name)


@dataclass(frozen=True)
class ApplySettings:
    """Where and how one run packs."""

    root: Path
    #: The root from the project, recorded as each entry's ``original_path`` prefix.
    original_prefix: str
    checkout: str
    tar: TarTool
    max_inodes: int
    #: Hours by verdict string, from ``scratch.archive``.
    retention_hours: Mapping[str, float]
    clock: Callable[[], datetime]
    max_depth: int = DEFAULT_MAX_DEPTH
    #: A session directory empty this long after its last recorded birth is removed; None: never.
    empty_session_hours: float | None = None
    #: ``(st_dev, st_ino)`` the root must have when opened; None: not checked (a top-level root).
    expected_identity: tuple[int, int] | None = None
    #: Set only while a cap is at block (Task 5.5); None: due entries only.
    pressure: Pressure | None = None
    #: False only for a worktree evacuation (Task 6.2): its ``original_prefix`` is
    #: the main checkout's too, so expiry would judge the main checkout's archives
    #: by the worktree's claims and references. Reclaim and resume still run.
    expire: bool = True
    #: The git-side steps for an entry holding a releasable detached worktree (N880):
    #: ``mark`` before the entry is claimed, ``prune`` once after a pass that archived one.
    #: None: registrations are left (a worktree evacuation never sets it).
    release_worktrees: WorktreeReleaser | None = None
    #: The reviewed route (issue #608): only these top-level names may be archived, each
    #: bound by ``pressure.identities`` whether due or not. None: every actionable row.
    only: frozenset[str] | None = None
    #: Called with each archive id expiry deleted, to drop the refs that pinned its
    #: worktree's commits (issue #608); returns "" or a note. None: nothing pinned.
    drop_pins: Callable[[str], str] | None = None


#: Why a row outside :attr:`ApplySettings.only` was left.
NOT_REVIEWED: Final[str] = "not in the reviewed set"


@dataclass(frozen=True)
class EntryOutcome:
    """What one run did with one entry the classification listed."""

    name: str
    #: archived | not-actionable | not-fingerprinted | refused | renamed-back | stuck | left-claimed
    outcome: str
    reason: str = ""
    archive_id: str = ""


@dataclass(frozen=True)
class ApplyResult:
    """Everything one apply run did and found."""

    complete: bool
    incomplete_reasons: tuple[str, ...]
    reclaimed: tuple[Reclaimed, ...]
    resumed: tuple[Resumed, ...]
    entries: tuple[EntryOutcome, ...]
    expired: tuple[ExpiryOutcome, ...]
    unfinished_adoptions: tuple[AdoptEvent, ...]
    audit: StoreAudit
    notes: tuple[str, ...]
    #: Entries this run's own classification could not walk to the end: kept, never
    #: claimed (issue #608). The run's report, never an earlier one, names them.
    deferred: tuple[str, ...] = ()


def _no_step(step: str, name: str) -> None:
    """The default ``after_step``: nothing."""


def apply_sweep(
    store: ArchiveStore,
    facts: ApplyFacts,
    settings: ApplySettings,
    *,
    after_step: Callable[[str, str], None] = _no_step,
) -> ApplyResult:
    """Run one apply pass; the caller holds ``store.lock()``.

    ``after_step(step, name)`` is called after each claim, pack and record
    append; tests raise from it to simulate a kill between steps.
    """
    store.require_lock("apply")
    notes: list[str] = []
    root_fd = open_dir(settings.root)
    if settings.expected_identity is not None:
        info = os.fstat(root_fd)
        if (info.st_dev, info.st_ino) != settings.expected_identity:
            os.close(root_fd)
            # Checked before any reclaim or resume: nothing in a swapped directory is touched.
            return acted_on_nothing(
                store, f"{settings.root.name} is not the directory that was listed"
            )
    try:
        reclaimed = reclaim_staging(store, max_depth=settings.max_depth)
        resumed = tuple(
            _resume(root_fd, name, store, settings)
            for name in bounded_names(root_fd, settings.max_inodes)
            if name.startswith(CLAIM_PREFIX)
        )
        # Listed again: a claim renamed back above is an entry to judge this run.
        names = bounded_names(root_fd, settings.max_inodes)
        fingerprints, foreign = _fingerprint_all(root_fd, names, settings)
        report = _same_directory(root_fd, facts.classify())
        entries = [
            (
                EntryOutcome(row.name, "not-actionable", NOT_REVIEWED)
                if settings.only is not None and row.name not in settings.only
                else (
                    foreign[row.name]
                    if row.name in foreign
                    and not blocking_reasons(report)
                    and _actionable(row, settings.pressure, settings.root)
                    else _apply_row(
                        root_fd, row, report, fingerprints, store, facts, settings, after_step
                    )
                )
            )
            for row in _pressure_order(report.rows)
        ]
        if settings.release_worktrees is not None and _archived_a_worktree(report, entries):
            notes.append(settings.release_worktrees.prune())
        adoptions = unfinished_adoptions(store)
        if adoptions:
            notes.append(
                f"{len(adoptions)} unfinished adoption(s) reported, not finished: "
                "finishing needs a verdict only a fresh row supplies"
            )
        expired = _expire(root_fd, store, facts, settings, notes) if settings.expire else ()
        audit = store.audit()
        if audit.unrecorded_archives:
            notes.append(
                f"{len(audit.unrecorded_archives)} archive(s) no record names "
                "(a run stopped between pack and record): left in place"
            )
    finally:
        os.close(root_fd)
    return ApplyResult(
        complete=report.complete,
        incomplete_reasons=report.incomplete_reasons,
        reclaimed=reclaimed,
        resumed=resumed,
        entries=tuple(entries),
        expired=expired,
        unfinished_adoptions=adoptions,
        audit=audit,
        notes=tuple(notes),
        deferred=unwalked_rows(report),
    )


def _archived_a_worktree(report: SweepReport, entries: list[EntryOutcome]) -> bool:
    """True when an entry holding a releasable detached worktree was archived this pass."""
    holders = {row.name for row in report.rows if row.releasable_worktrees}
    return any(
        outcome.outcome == OUTCOME_ARCHIVED and outcome.name in holders for outcome in entries
    )


def acted_on_nothing(store: ArchiveStore, reason: str) -> ApplyResult:
    """An incomplete result for a root no step touched."""
    return ApplyResult(
        complete=False,
        incomplete_reasons=(reason,),
        reclaimed=(),
        resumed=(),
        entries=(),
        expired=(),
        unfinished_adoptions=(),
        audit=store.audit(),
        notes=(),
    )


def _same_directory(root_fd: int, report: SweepReport) -> SweepReport:
    """``report`` made incomplete when it listed a directory other than the one ``root_fd`` holds.

    A session sub-report records the identity it listed; the root opened here by
    path may have been swapped since, so nothing acts unless the two agree.
    """
    if report.identity is None:
        return report
    info = os.fstat(root_fd)
    if (info.st_dev, info.st_ino) == report.identity:
        return report
    reason = f"{Path(report.root).name} is not the directory that was listed: nothing acted on"
    return dataclasses.replace(
        report, complete=False, incomplete_reasons=(*report.incomplete_reasons, reason)
    )


def session_facts(
    parent: ApplyFacts,
    session: str,
    *,
    session_dir: Path,
    child_live: Callable[[str], bool],
    child_referenced: Callable[[str], bool],
    container_referenced: Callable[[], bool],
    container_live: Callable[[], bool],
) -> ApplyFacts:
    """Fresh facts for one session directory's children, read through the parent's.

    The classification is the parent's fresh one, narrowed to ``session``'s
    sub-report; a session no longer listed gives an incomplete empty report, so
    nothing acts. A child is held as live when it, or the session directory as
    a container (``container_live``: the sweep's own judgement of what holds
    every sibling), is, or when ``session_dir`` holds a keep marker now
    (:func:`_session_kept`); referenced when it is, or when anything names the
    container (``container_referenced``: the parent's root sites or an unknown
    reference set).
    """

    def classify() -> SweepReport:
        report = parent.classify()
        found = [sub for sub in report.sessions if Path(sub.root).name == session]
        if len(found) == 1 and not blocking_reasons(report):
            return found[0]
        reason = f"session directory {session} is not listed by a complete fresh classification"
        return SweepReport(session, (), False, (reason,), ())

    return ApplyFacts(
        classify=classify,
        entry_live=lambda name: (
            _session_kept(session_dir) or child_live(name) or container_live()
        ),
        referenced=lambda name: container_referenced() or child_referenced(name),
        discard_shared_reading=parent.discard_shared_reading,
    )


def _session_kept(session_dir: Path) -> bool:
    """True when the session holds a ``.scratch-keep`` now, or that cannot be read (fail closed).

    Read again at apply time: a marker added after the classification still
    holds every child. Decided by :func:`keep_marker_present`, the rule the
    classification and an entry root's marker are read by.
    """
    return keep_marker_present(session_dir)


def apply_sessions(
    store: ArchiveStore,
    facts: ApplyFacts,
    settings: ApplySettings,
    for_session: Callable[[str], ApplyFacts],
    *,
    after_step: Callable[[str, str], None] = _no_step,
    record_names: Mapping[str, str] | None = None,
) -> tuple[tuple[str, ApplyResult], ...]:
    """One apply pass per session directory a fresh ``facts`` classification lists.

    Run after the root's own pass with the same lock held. Each session
    directory is a root of its own whose entries are its children; the
    directory itself is never an entry here. ``for_session(name)`` supplies
    the facts (normally :func:`session_facts`). ``record_names`` maps a session
    directory to the directory its children's records name, for a worktree's
    session whose restore directory in the main checkout has another name
    (the same session id); a session not in it is recorded under its own name.
    """
    names = record_names or {}
    store.require_lock("apply")
    listed = [(Path(sub.root).name, sub.identity) for sub in facts.classify().sessions]
    results: list[tuple[str, ApplyResult]] = []
    for name, identity in listed:
        if not is_session_dir_name(name):
            continue
        if identity is None:
            results.append((name, acted_on_nothing(store, f"{name}: no identity was recorded")))
            continue
        sub_settings = dataclasses.replace(
            settings,
            root=settings.root / name,
            original_prefix=f"{settings.original_prefix}/{names.get(name, name)}",
            expected_identity=identity,
        )
        try:
            result = apply_sweep(store, for_session(name), sub_settings, after_step=after_step)
        except OSError as exc:
            # One session that cannot be opened (gone, or a link) never stops the others.
            reason = f"{name} could not be opened: {type(exc).__name__}"
            results.append((name, acted_on_nothing(store, reason)))
            continue
        removal = _remove_if_empty(store, facts, settings, name) if result.complete else ""
        if removal:
            result = dataclasses.replace(result, notes=(*result.notes, removal))
        results.append((name, result))
    return tuple(results)


def _remove_if_empty(
    store: ArchiveStore, facts: ApplyFacts, settings: ApplySettings, name: str
) -> str:
    """Step 4: remove session directory ``name`` when it is empty and old; a note, or "".

    Held while the directory is live in the root, or while any live (not
    expired) archive record names a path inside it: its restore needs the
    directory to exist.
    """
    if settings.empty_session_hours is None:
        return ""
    inside = f"{settings.original_prefix}/{name}/"
    born_before = settings.clock().timestamp() - settings.empty_session_hours * 3600

    def held() -> bool:
        # The last check before the removal: never reuse a process read taken earlier.
        facts.discard_shared_reading()
        if facts.entry_live(name):
            return True
        gone = expired_ids(store.read_events())
        return any(
            record.original_path.startswith(inside) and record.archive_id not in gone
            for record in store.read_index().records
        )

    try:
        root_fd = open_dir(settings.root)
    except OSError as exc:
        return f"session directory {name} kept: root could not be opened ({type(exc).__name__})"
    try:
        reason = remove_empty_session_dir(root_fd, name, born_before=born_before, held=held)
    except (OSError, StoreRefused) as exc:
        reason = f"removal failed: {type(exc).__name__}"
        log_and_continue(
            _LOG, exc, reason=f"session directory {name} kept: empty-directory removal failed"
        )
    finally:
        os.close(root_fd)
    if not reason:
        return f"session directory {name} removed: empty and old"
    if reason in _ROUTINE_KEEPS:
        return ""
    return f"session directory {name} kept: {reason}"


#: Why a session directory normally stays; not worth a note on every run.
_ROUTINE_KEEPS = frozenset({"not empty", "a recent session or child birth"})


def _resume(
    root_fd: int, claimed_name: str, store: ArchiveStore, settings: ApplySettings
) -> Resumed:
    """Resume one leftover claim; a refusal leaves it whole and is reported stuck."""
    name = claimed_name.removeprefix(CLAIM_PREFIX)
    try:
        return resume_claimed(
            root_fd,
            claimed_name,
            store,
            checkout=settings.checkout,
            tar=settings.tar,
            max_inodes=settings.max_inodes,
            clock=settings.clock,
            retention_hours=settings.retention_hours,
            max_depth=settings.max_depth,
        )
    except (RemoveRefused, ValueError) as exc:
        return Resumed(name, "stuck", f"resume refused: {exc}")


def _fingerprint_all(
    root_fd: int, names: list[str], settings: ApplySettings
) -> tuple[dict[str, Fingerprint], dict[str, EntryOutcome]]:
    """Each unclaimed entry's fingerprint, and the entries refused before any claim.

    An entry that cannot be walked is left out. One holding an inode another
    user owns is refused here, so no claim is recorded and no rename is made
    for it run after run; pack refuses it again in case ownership changes later.
    """
    prints: dict[str, Fingerprint] = {}
    foreign: dict[str, EntryOutcome] = {}
    for name in names:
        if name.startswith(CLAIM_PREFIX):
            continue
        try:
            listing = walk_tree(
                root_fd, name, max_inodes=settings.max_inodes, max_depth=settings.max_depth
            )
            refuse_unrestorable(listing, name)
            prints[name] = fingerprint_of(listing)
        except PackRefused as exc:
            foreign[name] = EntryOutcome(name, "refused", str(exc))
            log_and_continue(
                _LOG,
                exc,
                reason=f"{name}: owned by another user, refused and reported as an outcome",
                level=logging.INFO,
            )
        except (WalkRefused, OSError) as exc:
            log_and_continue(
                _LOG,
                exc,
                reason=f"{name!r} cannot be walked, so it is left out and never claimed",
            )
    return prints, foreign


def _candidate(row: EntryRow, pressure: Pressure | None) -> bool:
    """Not yet due, held by its TTL alone, actionable underneath, idle long enough.

    What the ``--apply`` question counts and :func:`consent_to` binds. A row
    LIVE for a liveness reason carries no ``ttl_hold``, so it never matches.
    """
    if pressure is None or row.due:
        return False
    if pressure.evacuating and is_session_dir_name(row.name):
        # A session directory is a container judged by its children, never packed whole.
        eligible = row.ttl_hold in ACTIONABLE | {Verdict.REFERENCED}
    elif pressure.evacuating:
        eligible = row.ttl_hold in ACTIONABLE or _evacuation_releases(row, pressure)
    else:
        eligible = row.ttl_hold in ACTIONABLE
    return eligible and row.idle_for() >= pressure.idle_hours * 3600.0


def _evacuating(row: EntryRow, pressure: Pressure | None) -> bool:
    """A worktree evacuation's row that is not a session directory, walked to the end."""
    return (
        pressure is not None
        and pressure.evacuating
        and row.walk_complete
        # A session directory is a container judged by its children, never packed whole.
        and not is_session_dir_name(row.name)
    )


def _evacuating_never_expiring(row: EntryRow, pressure: Pressure | None) -> bool:
    """A REFERENCED or STUCK row (old, or young by ``ttl_hold``) of a worktree evacuation."""
    return _evacuating(row, pressure) and pending_verdict(row) in _NEVER_EXPIRING_ON_EVACUATION


def _evacuating_session_held(row: EntryRow, pressure: Pressure | None) -> bool:
    """A row of a worktree evacuation LIVE only through its session directory's hold (N846)."""
    return (
        _evacuating(row, pressure)
        and pending_verdict(row) is Verdict.LIVE
        and row.held_by_container
    )


def _evacuation_releases(row: EntryRow, pressure: Pressure | None) -> bool:
    """What an evacuation archives beyond the actionable verdicts."""
    return _evacuating_never_expiring(row, pressure) or _evacuating_session_held(row, pressure)


def _reference_holds(row: EntryRow, pressure: Pressure | None) -> bool:
    """False only for a REFERENCED or STUCK row of an evacuation.

    The claim-time reference re-check exists so that nothing a tracked file
    cites is lost. A REFERENCED row is cited by definition, and a STUCK one may
    be (its reference scan may be what failed); both archives never expire
    (:func:`_record`), so the re-check would only refuse what the never-expiring
    archive already protects. Every other row is still checked.
    """
    return not _evacuating_never_expiring(row, pressure)


def _pressured(row: EntryRow, pressure: Pressure | None, root: str | Path) -> bool:
    """A candidate the human consented to; an unbound Pressure consents to nothing."""
    return (
        pressure is not None
        and pressure.consented is not None
        and _candidate(row, pressure)
        and _entry_key(root, row.name) in pressure.consented
    )


def _actionable(row: EntryRow, pressure: Pressure | None, root: str | Path) -> bool:
    if not row.walk_complete:
        return False
    if row.due:
        return row.verdict in ACTIONABLE or _evacuation_releases(row, pressure)
    return _pressured(row, pressure, root)


def _pressure_order(rows: tuple[EntryRow, ...]) -> list[EntryRow]:
    """Due entries in report order, then the rest largest directory count first."""
    due = [row for row in rows if row.due]
    rest = sorted((row for row in rows if not row.due), key=lambda row: -row.directories)
    return due + rest


def _skip_reason(row: EntryRow) -> str:
    """Why a skipped row was skipped: a TTL-held row names its held verdict, not the bare LIVE."""
    if row.ttl_hold is None:
        return row.verdict.value
    return f"{pending_verdict(row).value} (not yet due: within its TTL)"


def _safe_fresh(facts: ApplyFacts, name: str, *, check_references: bool) -> str | None:
    """:func:`_refusal` after the claim's rename, on a process table read now, never an older one."""
    facts.discard_shared_reading()
    return _refusal(facts, name, check_references=check_references)


def _refusal(facts: ApplyFacts, name: str, *, check_references: bool = True) -> str | None:
    """None when a fresh liveness and reference reading both say the entry may go; else why not.

    ``check_references`` is False only for a REFERENCED or STUCK row of a worktree
    evacuation, whose archive never expires (:func:`_reference_holds`); liveness is
    always read.
    """
    if facts.entry_live(name):
        return "entry is live"
    if check_references and facts.referenced(name):
        return "entry is referenced by a tracked file (or its references cannot be read)"
    return None


def _apply_row(
    root_fd: int,
    row: EntryRow,
    report: SweepReport,
    fingerprints: Mapping[str, Fingerprint],
    store: ArchiveStore,
    facts: ApplyFacts,
    settings: ApplySettings,
    after_step: Callable[[str, str], None],
) -> EntryOutcome:
    name = row.name
    # An entry whose walk did not finish only defers itself (issue #608); _actionable keeps it.
    if blocking_reasons(report) or not _actionable(row, settings.pressure, settings.root):
        return EntryOutcome(name, "not-actionable", _skip_reason(row))
    expected = fingerprints.get(name)
    if expected is None:
        return EntryOutcome(name, "not-fingerprinted", "no fingerprint taken before classification")
    bound = not row.due or settings.only is not None
    if bound and not _consent_holds(root_fd, settings, name):
        # record_claim then ties this inode to the fingerprint, so the chain holds to the claim.
        return EntryOutcome(name, "refused", "not the entry consented to (replaced or unproven)")
    if settings.release_worktrees is not None:
        try:
            for worktree in row.releasable_worktrees:
                settings.release_worktrees.mark(settings.root / worktree)
        except (OSError, RuntimeError) as exc:
            # Unmarked, its record could never be pruned once the tree is archived away.
            return EntryOutcome(name, "refused", f"worktree not marked as this side's: {exc}")
    archive_id = new_archive_id()
    try:
        # Recorded before the rename, so a leftover claim with no record is not ours.
        record_claim(
            store,
            expected,
            parent_fd=root_fd,
            name=name,
            archive_id=archive_id,
            original_path=str(PurePosixPath(settings.original_prefix) / name),
            checkout=settings.checkout,
            at=settings.clock(),
        )
    except (StoreRefused, OSError, ValueError) as exc:
        return EntryOutcome(name, "refused", f"claim not recorded: {exc}")
    try:
        result = claim(
            root_fd,
            name,
            expected,
            max_inodes=settings.max_inodes,
            max_depth=settings.max_depth,
            liveness_check=lambda: _safe_fresh(
                facts, name, check_references=_reference_holds(row, settings.pressure)
            ),
        )
    except (ClaimRefused, ValueError) as exc:
        return EntryOutcome(name, "refused", str(exc))
    except ClaimStuck as exc:
        return EntryOutcome(name, "stuck", str(exc))
    if isinstance(result, RenamedBack):
        return EntryOutcome(name, "renamed-back", result.reason)
    try:
        after_step(STEP_CLAIM, name)
        return _archive_claimed(result, archive_id, row, store, settings, after_step)
    finally:
        result.close()


def _archive_claimed(
    handle: Claimed,
    archive_id: str,
    row: EntryRow,
    store: ArchiveStore,
    settings: ApplySettings,
    after_step: Callable[[str, str], None],
) -> EntryOutcome:
    name = handle.name
    try:
        packed = pack(
            handle,
            store,
            archive_id,
            tar=settings.tar,
            max_inodes=settings.max_inodes,
            max_depth=settings.max_depth,
        )
    except (PackRefused, OSError) as exc:
        # An I/O error mid-pack renames back like a refusal; a partial archive it
        # leaves has no record, so the store audit reports it and nothing removes by it.
        try:
            back = release(handle, f"pack refused: {exc}")
        except ClaimStuck as stuck:
            return EntryOutcome(name, "stuck", str(stuck))
        return EntryOutcome(name, "renamed-back", back.reason)
    after_step(STEP_PACK, name)
    record = _record(row, packed, settings)
    try:
        store.append(record)
    except (StoreRefused, OSError) as exc:
        # The claim stays: the next run's resume finds no record and renames it back.
        return EntryOutcome(name, "left-claimed", f"record not appended: {exc}")
    after_step(STEP_APPEND, name)
    try:
        remove_claimed(
            handle.parent_fd,
            handle.claimed_name,
            store,
            record,
            tar=settings.tar,
            max_inodes=settings.max_inodes,
            max_depth=settings.max_depth,
            clock=settings.clock,
            retention_hours=settings.retention_hours,
            expected=handle.fingerprint,
        )
    except RemoveRefused as exc:
        return EntryOutcome(name, "left-claimed", str(exc), packed.archive_id)
    return EntryOutcome(name, OUTCOME_ARCHIVED, "", packed.archive_id)


def _record(row: EntryRow, packed: PackResult, settings: ApplySettings) -> ArchiveRecord:
    verdict = pending_verdict(row)
    proofs = row.proofs if row.ttl_hold is None else row.ttl_hold_proofs
    evacuating = settings.pressure is not None and settings.pressure.evacuating
    never_expires = _evacuating_never_expiring(row, settings.pressure)
    if never_expires:
        # STUCK may hide KEPT or PROTECTED: what it hides keeps no proof either.
        proofs = proofs if verdict is Verdict.REFERENCED else ()
    elif evacuating and (
        _evacuating_session_held(row, settings.pressure)
        or (not row.due and verdict is Verdict.DISPOSABLE)
    ):
        # A young entry has not earned the short hold; a session-held one never proved it.
        verdict, proofs = Verdict.UNCERTAIN, ()
    verdict_name = verdict.value
    packed_at = settings.clock()
    expires_at: datetime | None = None
    if not never_expires:
        # A cited or STUCK entry's archive never expires (null ``expires_at``), however old.
        hold = settings.retention_hours[verdict_name]
        if settings.pressure is not None and not row.due:
            # Packing early is not removing early: the TTL's remainder is added.
            hold += max(0.0, settings.pressure.ttl_hours - row.age_hours)
        expires_at = packed_at + timedelta(hours=hold)
    return ArchiveRecord(
        archive_id=packed.archive_id,
        original_path=str(PurePosixPath(settings.original_prefix) / row.name),
        checkout=settings.checkout,
        verdict=verdict_name,
        proof_ids=tuple(proof.value for proof in proofs),
        packed_at=packed_at.isoformat(),
        expires_at=expires_at.isoformat() if expires_at is not None else None,
        counts=dict(packed.counts),
        archive_size=packed.size,
        sha256=packed.sha256,
        skipped=packed.skipped,
        restore_command=RESTORE_COMMAND.format(archive_id=packed.archive_id),
    )


def _claim_present(root_fd: int, name: str) -> bool:
    try:
        os.stat(CLAIM_PREFIX + name, dir_fd=root_fd, follow_symlinks=False)
    except FileNotFoundError:
        return False
    return True


def _expire(
    root_fd: int,
    store: ArchiveStore,
    facts: ApplyFacts,
    settings: ApplySettings,
    notes: list[str],
) -> tuple[ExpiryOutcome, ...]:
    """Expire due archives LAST; hold any whose entry is still claimed or still named.

    A loose-file record (:data:`LOOSE_ROOT`) is judged by the project's reference
    set for ``untracked/`` alone: it has no claim here. A record of any other
    root cannot be checked from this one (neither its claim nor its references),
    so it is held.
    """
    prefix = PurePosixPath(settings.original_prefix)
    loose = PurePosixPath(LOOSE_ROOT)

    def still_referenced(records: tuple[ArchiveRecord, ...]) -> bool:
        for record in records:
            path = PurePosixPath(record.original_path)
            if path.parent == loose and prefix != loose:
                if facts.loose_referenced is None or facts.loose_referenced(path.name):
                    return True
                continue
            if path.parent != prefix:
                return True
            if _claim_present(root_fd, path.name) or facts.referenced(path.name):
                return True
        return False

    try:
        outcomes = expire_due(
            store,
            clock=settings.clock,
            retention_hours=settings.retention_hours,
            still_referenced=still_referenced,
        )
    except (ExpiryRefused, StoreRefused) as exc:
        notes.append(f"expiry did not run: {exc}")
        return ()
    if settings.drop_pins is not None:
        for outcome in outcomes:
            if outcome.outcome in ("expired", "finished"):
                note = settings.drop_pins(outcome.archive_id)
                if note:
                    notes.append(note)
    return outcomes
