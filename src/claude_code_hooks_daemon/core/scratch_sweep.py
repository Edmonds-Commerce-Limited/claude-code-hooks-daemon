"""The read-only scratch sweep: one verdict per entry, as a table or JSON (Plan 00627 Task 1.7).

The sweep is a report and nothing else. It lists, ``lstat``s and judges; it
never creates, moves, packs or removes anything, and prints no file content
and no delete command; a filing proposal is printed, never acted on. Git is run once per sweep in the project (tracked files
under the root, worktrees, live remote tips, and the tracked lines that name
a scratch path) and, for a due entry holding a
repository, inside that repository under the rules of
:mod:`~claude_code_hooks_daemon.core.scratch_repos`.

One :class:`~claude_code_hooks_daemon.core.scratch_walk.WalkBudget` covers the
whole run. Each entry is judged as soon as it is walked and its node list is
dropped before the next walk, so memory grows with the number of entries, not
the number of inodes. An entry reached after the budget is spent still gets a
row (STUCK, or LIVE when its root's ctime proves it), and the report says it is
incomplete and why.

Entries are judged one at a time, but one entry's ``.git`` pointer can depend
on another entry's git directory (F-BYPS 2). A post-pass reads every entry's
``.git`` file and ``commondir`` pointers: an entry another entry points into
is PROTECTED unless it is already LIVE, STUCK or PROTECTED. A pointer that
cannot be read, or an entry not walked to the end, leaves the dependencies
unknown: every DISPOSABLE row becomes STUCK and the report is incomplete.
"""

from __future__ import annotations

import dataclasses
import enum
import logging
import os
import re
import stat
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from claude_code_hooks_daemon.config.models import ScratchConfig
from claude_code_hooks_daemon.core.scratch_clock import NO_BIRTH_NOTE, EntryAge, entry_age
from claude_code_hooks_daemon.core.scratch_filing import (
    PlanIndex,
    Protection,
    build_plan_index,
    propose,
)
from claude_code_hooks_daemon.core.scratch_liveness import (
    LivenessInputs,
    entry_liveness,
    finished_commands_name,
    finished_released,
    session_hold_reasons,
)
from claude_code_hooks_daemon.core.scratch_pointer_records import PointerRecord, PointerRecords
from claude_code_hooks_daemon.core.scratch_references import (
    References,
    ReferenceSet,
    build_references,
)
from claude_code_hooks_daemon.core.scratch_repos import (
    ProjectGit,
    RepoFindings,
    blob_id,
    blob_length,
    classify_entry,
    read_small_regular_file,
)
from claude_code_hooks_daemon.core.scratch_session import (
    MANIFEST_NAME,
    is_session_dir_name,
    read_manifest,
)
from claude_code_hooks_daemon.core.scratch_verdict import (
    KEEP_MARKER,
    NOT_EVALUATED,
    Judgement,
    Proof,
    RepositoryMarker,
    Verdict,
    has_keep_marker,
    judge,
    keep_marker_present,
    uncovered_nodes,
)
from claude_code_hooks_daemon.core.scratch_walk import (
    EntryStats,
    Node,
    NodeKind,
    ScandirFn,
    WalkBudget,
    list_entries,
    walk_entry,
)
from claude_code_hooks_daemon.core.scratch_walk_cursor import rotate
from claude_code_hooks_daemon.core.scratch_worktree_release import RELEASE_REASON
from claude_code_hooks_daemon.core.untracked_roots import SweepRoot
from claude_code_hooks_daemon.utils.birth_time import birth_stamp
from claude_code_hooks_daemon.utils.bounded_walk import Bounded
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.path_containment import (
    path_is_relative_to,
    path_relative_to,
)

_LOG = logging.getLogger(__name__)
_SECONDS_PER_HOUR = 3600.0
_NANOSECONDS_PER_SECOND = 1_000_000_000

#: Said when no process working directory could be read at all.
NO_CWDS_NOTE = (
    "no process working directory could be read: the working-directory liveness "
    "signal was unavailable"
)


def liveness_unknown_reason(inputs: LivenessInputs) -> str:
    """Why the working-directory liveness signal proves nothing this sweep, or ''.

    Empty cwds (no ``/proc``, another pid namespace) or an unreadable pid that
    may hold more than our privileges means "no process sits in the entry" was
    never established (F-BYPS low). An unreadable plain process of our own
    (``unreadable_own_pids``) does not: on a desktop host our own non-dumpable
    agents are always there, so treating one as unknown held every entry for
    ever and the disk filled (GitHub #617, #732). Such a process is named in a
    note (:func:`unreadable_pids_note`) and an entry only it could be working
    in is protected by its idle time (TTL), as across a container boundary
    (#652); an entry due only by its maximum lifetime is held per entry
    instead (:func:`lifetime_hold_reason`).
    """
    if not inputs.cwds:
        return NO_CWDS_NOTE
    if inputs.unreadable_pids:
        pids = inputs.unreadable_pids
        named = ", ".join(
            f"pid {pid} ({inputs.process_names.get(pid, '?')})"
            for pid in pids[:MAX_NAMED_UNREADABLE_PIDS]
        )
        hidden = len(pids) - MAX_NAMED_UNREADABLE_PIDS
        more = f" and {hidden} more" if hidden > 0 else ""
        return f"{len(pids)} process(es) whose working directory could not be read: {named}{more}"
    return ""


def lifetime_hold_reason(inputs: LivenessInputs) -> str:
    """Why an entry due only by its maximum lifetime cannot be shown idle, or ''.

    The lifetime is measured from birth and ignores activity, so an unreadable
    plain process of our own may be writing in such an entry where nothing shows
    it. The TTL (idle time) is what the expiry-age protection rests on, so only
    an entry whose TTL has also run out is acted on while one exists.
    """
    if not inputs.unreadable_own_pids:
        return ""
    return (
        f"{len(inputs.unreadable_own_pids)} unprivileged process(es) of this user could not "
        f"be read (first pid {inputs.unreadable_own_pids[0]}), so an entry due only by its "
        "maximum lifetime, not its idle time, is held"
    )


#: The most unreadable pids :func:`unreadable_pids_note` names; the rest are counted.
MAX_NAMED_UNREADABLE_PIDS = 5


def unreadable_pids_note(inputs: LivenessInputs) -> str:
    """The note naming the plain processes of our own whose working directory could not be read."""
    unreadable = inputs.unreadable_own_pids
    if not unreadable:
        return ""
    named = ", ".join(str(pid) for pid in unreadable[:MAX_NAMED_UNREADABLE_PIDS])
    hidden = len(unreadable) - MAX_NAMED_UNREADABLE_PIDS
    more = f" and {hidden} more" if hidden > 0 else ""
    return (
        f"{len(unreadable)} unprivileged process(es) of this user could not "
        f"be read (pid {named}{more}): an entry only they work in is removed once its "
        "idle time runs out, and one due only by its maximum lifetime is held"
    )


#: Table order: what needs a human first, what is in use last.
_TABLE_ORDER = (
    Verdict.STUCK,
    Verdict.KEPT,
    Verdict.PROTECTED,
    Verdict.REFERENCED,
    Verdict.UNCERTAIN,
    Verdict.DISPOSABLE,
    Verdict.LIVE,
)

_REPOSITORY_LABEL = {
    RepositoryMarker.FOUND: "repository",
    RepositoryMarker.NONE: "-",
    RepositoryMarker.UNKNOWN: "unknown (walk incomplete)",
}


#: P3's per-sweep hashing bounds (DESIGN.md section 3.2): files and bytes read.
P3_MAX_FILES = 20_000
P3_MAX_BYTES = 256 * 1024 * 1024


@dataclass
class HashBudget:
    """How many files and bytes P3 may still hash in this sweep."""

    max_files: int = P3_MAX_FILES
    max_bytes: int = P3_MAX_BYTES
    spent: bool = False

    def take(self, size: int) -> bool:
        """Spend one file of ``size`` bytes; False (and spent) when it does not fit."""
        if self.spent or self.max_files < 1 or size > self.max_bytes:
            self.spent = True
            return False
        self.max_files -= 1
        self.max_bytes -= size
        return True


#: Said when P3's hashing budget ran out: files left are not proved, never STUCK.
P3_BUDGET_NOTE = "the P3 hashing budget ran out: later files were not hashed and stay UNCERTAIN"


@dataclass(frozen=True)
class EntryRow:
    """One entry's line of the report.

    The only per-node data it carries is :attr:`plain_nodes`, set on an UNCERTAIN entry of
    plain content and empty on every other row.
    """

    name: str
    kind: NodeKind
    verdict: Verdict
    reasons: tuple[str, ...]
    proofs: tuple[Proof, ...]
    repository: RepositoryMarker
    git_markers: tuple[str, ...]
    walk_complete: bool
    directories: int
    files: int
    bytes: int
    age_hours: float
    due: bool
    uncovered: tuple[str, ...]
    uncovered_count: int
    #: Where the entry could be filed, and the ``mv -n`` that would do it (empty: none).
    filing_destination: str = ""
    filing_command: str = ""
    #: :attr:`Judgement.ttl_hold`: set only on a LIVE row held by its TTL alone.
    #: This is the explicit split between "LIVE because young" (set) and "LIVE
    #: because in use" (None, with a liveness reason): a worktree evacuation
    #: releases the first after a quiet window and never the second.
    ttl_hold: Verdict | None = None
    ttl_hold_proofs: tuple[Proof, ...] = ()
    #: The reasons behind ``ttl_hold`` (see :attr:`Judgement.ttl_hold_reasons`).
    ttl_hold_reasons: tuple[str, ...] = ()
    #: Seconds since the newest activity in the entry (the TTL clock's own
    #: reading, unrounded). None when the row was built without one.
    idle_seconds: float | None = None
    #: True when a finished background command (its recorded process exited) names the
    #: entry and the entry was quiet long enough for that command to be released.
    released_by_finished: bool = False
    #: True when the row is LIVE only because its session directory is held, every
    #: hold of that directory is LIVE and nothing about it is unproved
    #: (:func:`_carried_down`), never because the entry itself is in use. A merged
    #: worktree's evacuation re-reads that hold with live signals alone (N846).
    held_by_container: bool = False
    #: Roots, from the scratch root, of the detached worktrees in the entry that the apply
    #: step releases (mark, delete, then prune) when it deletes the entry (N880).
    releasable_worktrees: tuple[str, ...] = ()
    #: True when the row is due by its maximum lifetime alone (:attr:`EntryAge.lifetime_only`):
    #: the apply step re-checks such an entry against unreadable processes of our own.
    lifetime_only: bool = False
    #: :attr:`Judgement.plain_nodes` / :attr:`Judgement.plain_why`: the inventory of an
    #: UNCERTAIN entry of plain content, and why one is not. Read only by ``scratch retire``
    #: (GitHub #1050); the sweep holds such an entry whatever they say.
    plain_nodes: tuple[Node, ...] = ()
    plain_why: str = ""
    #: False for an entry a scoped run (GitHub #1051) only walked for git pointers. Its
    #: verdict is a placeholder: :func:`pending_verdict` reads it as STUCK whatever it says,
    #: so a caller that forgets the scope still acts on nothing.
    judged: bool = True

    def idle_for(self) -> float:
        """Seconds idle: the exact reading, else the rounded ``age_hours``."""
        return self.idle_seconds if self.idle_seconds is not None else self.age_hours * 3600.0


def pending_verdict(row: EntryRow) -> Verdict:
    """The verdict an action would act on: a TTL-held row's ``ttl_hold``, else its verdict.

    An unjudged row (:attr:`EntryRow.judged` False) is STUCK, whatever its fields say.
    """
    if not row.judged:
        return Verdict.STUCK
    return row.ttl_hold if row.ttl_hold is not None else row.verdict


@dataclass(frozen=True)
class SweepReport:
    """The whole dry run."""

    root: str
    rows: tuple[EntryRow, ...]
    complete: bool
    incomplete_reasons: tuple[str, ...]
    notes: tuple[str, ...]
    not_evaluated: tuple[str, ...] = NOT_EVALUATED
    #: One report per session directory, whose children are its entries (Task 4.3).
    sessions: tuple[SweepReport, ...] = ()
    #: A session sub-report's ``(st_dev, st_ino)``: the directory it listed, checked by apply.
    identity: tuple[int, int] | None = None
    #: The incomplete reasons that stop every action (issue #608). The rest only defer
    #: the entries whose walk did not finish, which are never actionable anyway. None:
    #: every reason blocks (fail closed for a report built without the split).
    blocking: tuple[str, ...] | None = None
    #: The entry the next walk should start at, when this walk was cut short by its
    #: budget (issue #617): the first entry it never started. None: start at the beginning.
    resume_from: str | None = None


def blocking_reasons(report: SweepReport) -> tuple[str, ...]:
    """Why no entry of ``report`` may be acted on; empty when only some entries were deferred."""
    return report.incomplete_reasons if report.blocking is None else report.blocking


def unwalked_rows(report: SweepReport) -> tuple[str, ...]:
    """``report``'s own entries (not its session children) whose walk did not finish."""
    return tuple(row.name for row in report.rows if not row.walk_complete)


def deferred_entries(report: SweepReport) -> tuple[str, ...]:
    """Every entry, root and session children (``session/child``), whose walk did not finish.

    Such an entry is kept for this run: it is never actionable, and it is the
    reason a report can be incomplete while its other entries may still be swept.
    """
    children = [
        f"{Path(sub.root).name}/{name}" for sub in report.sessions for name in unwalked_rows(sub)
    ]
    return (*unwalked_rows(report), *children)


@dataclass(frozen=True)
class _Container:
    """A session directory judged as a sub-root: what overrules its children, and their TTLs."""

    #: ``(verdict, reason)`` pairs computed from the container itself, never from its row.
    holds: tuple[tuple[Verdict, str], ...]
    #: Why a DISPOSABLE child cannot be proved so; "" when nothing says so.
    unproved: str
    #: TTL hours ``scratch new --ttl-hours`` recorded per child.
    recorded_ttl: dict[str, int]
    #: ``(st_dev, st_ino)`` of the directory the parent judged a session directory.
    identity: tuple[int, int] | None = None


def _relative(root: Path, project_root: Path) -> str | None:
    """``root`` from the project root, or None for a root outside the project."""
    if not path_is_relative_to(root, project_root):
        return None
    return path_relative_to(root, project_root).as_posix()


def _root_problem(root: Path) -> tuple[str, bool]:
    """Why ``root`` cannot be listed, and whether that is "it does not exist"."""
    try:
        info = root.lstat()
    except FileNotFoundError:
        return f"scratch root {root} does not exist: nothing to sweep", True
    except OSError as exc:
        return f"scratch root {root} could not be read: {type(exc).__name__}", False
    if stat.S_ISLNK(info.st_mode):
        return f"scratch root {root} is a link: not followed", False
    if not stat.S_ISDIR(info.st_mode):
        return f"scratch root {root} is not a directory", False
    return "", False


def run_sweep(
    sweep_root: SweepRoot,
    *,
    config: ScratchConfig,
    now: float,
    budget: WalkBudget,
    inputs: LivenessInputs,
    project_root: Path,
    project_git: ProjectGit | None,
    scandir: ScandirFn = os.scandir,
    hash_budget: HashBudget | None = None,
    plan_dir: str | None = None,
    classify_young_repos: bool = False,
    evacuating: bool = False,
    resume_from: str | None = None,
    progress: SweepProgressFn | None = None,
    ignore_pids: frozenset[int] = frozenset(),
    priority_session: str | None = None,
    priority_budget: Callable[[], WalkBudget] | None = None,
    scoped_entries: frozenset[str] | None = None,
    pointer_records: PointerRecords | None = None,
) -> SweepReport:
    """Judge every entry of a resolved sweep root; read only.

    ``ignore_pids`` are processes the session directories' LIVE holds do not count (a
    working directory at the session, text naming it): every other process still holds
    the directory's children, and an entry's own liveness is unaffected (an ignored
    process with an open file or a working directory inside an entry still holds it).
    Only ``scratch retire`` sets it, to the processes waiting on it (its ancestors).

    The root comes from :func:`~claude_code_hooks_daemon.core.untracked_roots.resolve_sweep_root`,
    so a refused root (``untracked/repos``, a reference root, a ``"*"`` TTL) is
    reported and never listed, and an entry holding a never-swept path is skipped.
    ``project_git`` is the project's repository read once (None: git unavailable,
    so every due entry is STUCK: nothing can be proved about tracked files).
    ``plan_dir`` is the project's plan directory, indexed once for filing
    proposals (None: no plan folder is proposed).
    ``classify_young_repos`` classifies the repositories of entries still inside
    their TTL as well; only a merged worktree's evacuation sets it (N846), so
    plain pressure mode never finds a young repository eligible.
    ``evacuating`` marks a merged worktree's evacuation; only then does an
    unreadable git pointer stop being a refusal of the whole sweep (N859).

    Each real session directory that is not itself a repository is judged again
    as a sub-root of its own (``SweepReport.sessions``): its children are the
    entries, one level only (Task 4.3).

    The root's entries are walked from ``resume_from`` round to the one before
    it (issue #617), so a walk the budget cuts short is continued by the next
    run (``SweepReport.resume_from``); rows are reported in name order either
    way. ``progress`` is called as ``(root, done, total)`` before the first
    entry of the root and after each one.

    ``priority_session`` names one top-level entry (the caller's session
    directory) that is walked first, in place of ``resume_from``, and on budgets
    of its own: ``priority_budget`` makes a fresh :class:`WalkBudget` for its row
    and another for its walk as a session directory, each with a fresh
    :class:`HashBudget`, so sibling sessions spending the shared budget cannot
    leave it unjudged (GitHub #975). References and dependencies still come
    from the whole root, so while a sibling is not walked to the end, a session
    holding git data still has its actionable children held (issue #608), and a
    session whose own row was cut short passes that hold to its git-holding
    children. The worst case spends the shared budget plus two fresh pairs (about
    three times one budget) and walks the session twice. Only ``scratch retire``
    sets it.

    ``pointer_records`` (scoped runs only) spares the walk of an entry that is kept: a young
    record of an unchanged entry root stands in for its pointer walk, never for the priority
    session's own row and never for a judged entry. A complete, clean walk is recorded.

    ``scoped_entries`` (with ``priority_session``) names the children of that session
    directory to judge; nothing else is judged (GitHub #1051). Every other entry, and
    every other session directory, is still walked, but only for the git pointers that
    could lead into a judged entry: it gets a STUCK placeholder row, no liveness, no
    git classification and no sub-report. The root-wide inputs (tracked files,
    references, the session directory's own holds, pointers, an unread pointer or
    an unwalked entry) are computed as for the whole root, so no protection is dropped.

    Raises:
        ValueError: only one of ``priority_session`` and ``priority_budget`` is given, or
            ``scoped_entries`` is given without ``priority_session`` or with ``resume_from``
            (a scoped run never reads or moves the sweep's walk cursor).
    """
    if (priority_session is None) != (priority_budget is None):
        raise ValueError("priority_session and priority_budget are given together or not at all")
    if scoped_entries is not None and priority_session is None:
        raise ValueError("scoped_entries needs the priority_session that holds them")
    if scoped_entries is not None and resume_from is not None:
        raise ValueError("a scoped run never takes the sweep's walk cursor (resume_from)")
    return _run(
        sweep_root,
        _Context(
            config,
            now,
            budget,
            inputs,
            project_root,
            project_git,
            scandir,
            plan_dir,
            classify_young_repos,
            evacuating,
            progress,
            ignore_pids,
            priority_session,
            priority_budget,
            scoped_entries,
            pointer_records,
        ),
        hash_budget or HashBudget(),
        None,
        resume_from,
    )


@dataclass(frozen=True)
class _Context:
    """What every sub-root of one sweep shares."""

    config: ScratchConfig
    now: float
    budget: WalkBudget
    inputs: LivenessInputs
    project_root: Path
    project_git: ProjectGit | None
    scandir: ScandirFn
    plan_dir: str | None
    classify_young_repos: bool = False
    evacuating: bool = False
    progress: SweepProgressFn | None = None
    ignore_pids: frozenset[int] = frozenset()
    #: The top-level entry walked first and on budgets of its own (see run_sweep).
    priority: str | None = None
    priority_budget: Callable[[], WalkBudget] | None = None
    #: The priority session's children judged; None: every entry is (see run_sweep).
    scope: frozenset[str] | None = None
    #: Records that spare the pointer walk of an entry a scoped run only keeps (Plan 00671 2.6).
    records: PointerRecords | None = None

    def judges(self, name: str, container: _Container | None) -> bool:
        """True when entry ``name`` of this root is judged, False when only walked for pointers."""
        if self.scope is None:
            return True
        return container is not None and name in self.scope

    def own_budgets(
        self, name: str, container: _Container | None
    ) -> tuple[WalkBudget, HashBudget] | None:
        """Fresh budgets when ``name`` is the priority entry of the top-level root, else None."""
        if container is not None or name != self.priority or self.priority_budget is None:
            return None
        return self.priority_budget(), HashBudget()


#: ``(root, entries judged, entries in all)``: see :class:`~.scratch_progress.SweepProgress`.
SweepProgressFn = Callable[[str, int, int], None]


def _run(
    sweep_root: SweepRoot,
    ctx: _Context,
    hashing: HashBudget,
    container: _Container | None,
    resume_from: str | None = None,
    inherited: str = "",
) -> SweepReport:
    """One root's report; ``container`` is set when the root is a session directory.

    ``inherited`` is the root above's deferral, passed to a session directory whose own
    row was not walked to the end (see :func:`_with_dependencies`).
    """
    config, now, budget, inputs = ctx.config, ctx.now, ctx.budget, ctx.inputs
    project_root, project_git, scandir = ctx.project_root, ctx.project_git, ctx.scandir
    root = sweep_root.path
    notes: list[str] = []
    liveness_unknown = liveness_unknown_reason(inputs)
    if sweep_root.refusal or sweep_root.ttl_hours is None:
        return SweepReport(str(root), (), False, (sweep_root.refusal,), tuple(notes))
    ttl_hours = sweep_root.ttl_hours
    notes.extend(sweep_root.notes)
    if sweep_root.apply_refusal:
        notes.append(f"not apply-eligible: {sweep_root.apply_refusal}")
    problem, absent = _root_problem(root)
    if absent:
        return SweepReport(str(root), (), True, (), (*notes, problem))
    if problem:
        return SweepReport(str(root), (), False, (problem,), tuple(notes))
    listing = list_entries(root, scandir=scandir)
    if not listing.complete:
        return SweepReport(str(root), (), False, (listing.reason,), tuple(notes))
    if container is not None and _identity(root) != container.identity:
        # Swapped between the parent's check and this listing: what was listed is not it.
        changed = f"session directory {root.name} changed while it was listed"
        return SweepReport(str(root), (), False, (changed,), tuple(notes))
    resolved_root = root.resolve()
    relative_root = _relative(resolved_root, project_root.resolve())
    tracked = _tracked_by_entry(project_git, project_root, relative_root)
    references = build_references(project_git, relative_root)
    filing = _Filing(
        build_plan_index(project_root, ctx.plan_dir),
        project_root,
        relative_root,
        config.filing.max_bytes,
    )
    if project_git is not None and project_git.verified_note:
        notes.append(f"remote proof: {project_git.verified_note}")
    names = [
        name
        for name in listing.value
        if name not in sweep_root.skip and not (container and container_file(name))
    ]
    births = _entry_births(root, [name for name in names if ctx.judges(name, container)], notes)
    # Only the top-level root reports progress: a line per session directory is noise.
    progress = ctx.progress if container is None else None
    start = resume_from
    if container is None and ctx.priority in names:
        start = ctx.priority
    order = rotate(names, start if container is None else None)
    if progress is not None:
        progress(str(root), 0, len(order))
    judged_by_name: dict[str, tuple[EntryRow, _Pointers]] = {}
    next_start: str | None = None
    for index, name in enumerate(order):
        already_spent = bool(budget.spent_reason)
        own = ctx.own_budgets(name, container)
        entry_budget, entry_hashing = own if own is not None else (budget, hashing)
        if ctx.judges(name, container):
            judged_by_name[name] = _judge_entry(
                root,
                resolved_root,
                relative_root,
                name,
                _clock(name, ttl_hours, config.max_lifetime_hours, now, container, births[name]),
                entry_budget,
                inputs,
                scandir,
                _EntryGit(
                    project_git,
                    None if tracked is None else tracked.get(name, ()),
                    entry_hashing,
                    references.for_entry(name),
                    ctx.classify_young_repos,
                ),
                filing,
            )
        else:
            # The entry that holds the judged ones is always walked live, never from a record.
            holds_judged = container is None and name == ctx.priority
            judged_by_name[name] = _walked_for_pointers(
                root,
                resolved_root,
                name,
                now,
                entry_budget,
                scandir,
                None if holds_judged else ctx.records,
            )
        if own is None and not already_spent and budget.spent_reason and index + 1 < len(order):
            # The entry that spent the budget is retried only once the walk wraps
            # round, so one entry too large for a run cannot stall the cursor.
            next_start = order[index + 1]
        if progress is not None:
            progress(str(root), index + 1, len(order))
    judged = [judged_by_name[name] for name in names]
    dependencies = _with_dependencies(judged, inherited if container is not None else "")
    rows, dependency_unknown = dependencies.rows, dependencies.unknown
    sessions: list[SweepReport] = []
    if container is None:
        # A session whose row was not walked to the end may hold git data an unwalked
        # entry's pointer leads into, though its own children are walked in full: they
        # inherit the deferral (#975 review).
        unwalked = {row.name for row, pointers in judged if pointers.unwalked}
        for row in rows:
            inherit = dependencies.deferred if row.name in unwalked else ""
            identity = _splits(root, row)
            if identity is not None and (ctx.scope is None or row.name == ctx.priority):
                held = _container_holds(
                    root,
                    row.name,
                    _Parent(resolved_root, relative_root, references, dependencies.depended_on),
                    inputs,
                    dependency_unknown
                    or (dependencies.deferred if row.name in dependencies.exposed else ""),
                    ignore_pids=ctx.ignore_pids,
                )
                held = dataclasses.replace(held, identity=identity)
                sub_root = dataclasses.replace(sweep_root, path=root / row.name, skip=(), notes=())
                own = ctx.own_budgets(row.name, container)
                if own is None:
                    sessions.append(_run(sub_root, ctx, hashing, held, inherited=inherit))
                else:
                    # The priority session is walked as a container on fresh budgets too:
                    # its row's budget was made before every sibling was judged.
                    own_ctx = dataclasses.replace(ctx, budget=own[0], priority=None)
                    sessions.append(_run(sub_root, own_ctx, own[1], held, inherited=inherit))
        rows = [_held_if_session(root, row) for row in rows]
    else:
        rows = [_carried_down(row, container) for row in rows]
    if hashing.spent:
        notes.append(P3_BUDGET_NOTE)
    if container is None and inputs.skipped_other_users:
        notes.append(
            f"{inputs.skipped_other_users} process(es) of other users could not be read and "
            "were skipped (an entry only they work in can be judged idle and deleted)"
        )
    unreadable_note = unreadable_pids_note(inputs)
    if container is None and unreadable_note:
        notes.append(unreadable_note)
    if any(birth is None for birth in births.values()):
        # The filesystem reports no birth time for some entry: said once for all of them.
        notes.append(NO_BIRTH_NOTE)
    stopped = sum(not row.walk_complete for row in rows)
    reasons: list[str] = []
    # Reasons that only defer the entries not walked to the end (issue #608), and the
    # ones that block the whole run: each reason is filed in its kind where it is made.
    deferring: list[str] = []
    blocking: list[str] = []

    def block(reason: str) -> None:
        reasons.append(reason)
        blocking.append(reason)

    if stopped:
        noun = "entry" if stopped == 1 else "entries"
        deferring.append(f"{stopped} {noun} not walked to the end")
    if budget.spent_reason:
        deferring.append(budget.spent_reason)
    if dependencies.deferred:
        notes.append(dependencies.deferred)
    reasons.extend(deferring)
    if liveness_unknown:
        block(liveness_unknown)
    if tracked is None:
        block("the project's tracked files under the root could not be listed")
    if references.unknown:
        block(references.unknown)
    if dependency_unknown:
        if ctx.evacuating:
            # In a worktree evacuation an unread pointer leaves each actionable row
            # STUCK while every real hold still holds; what the pointer could name is
            # the files beside it plus refs in a git dir the evacuation never touches.
            notes.append(dependency_unknown)
        else:
            block(dependency_unknown)
    for sub in sessions:
        if not sub.complete:
            incomplete = f"session directory {Path(sub.root).name} is incomplete"
            if blocking_reasons(sub):
                block(incomplete)
            else:
                reasons.append(incomplete)
    return SweepReport(
        str(root),
        tuple(rows),
        not reasons,
        tuple(reasons),
        tuple(notes),
        sessions=tuple(sessions),
        identity=None if container is None else container.identity,
        blocking=tuple(blocking),
        resume_from=next_start,
    )


@dataclass(frozen=True)
class _Pointers:
    """Which other entries one entry's git pointers lead into, and what was unreadable."""

    #: ``(target entry name, pointing path from the scratch root)``.
    into: tuple[tuple[str, str], ...] = ()
    unknown: tuple[str, ...] = ()
    #: The entry was not walked to the end, so where its pointers lead is unknown.
    unwalked: bool = False
    #: The entry holds a path a git pointer can name (:func:`_holds_git_data`).
    holds_git_data: bool = False


#: Names of what a ``gitdir:``, ``commondir`` or ``alternates`` pointer leads into: a
#: git directory, a repository's own files, or an object store. An entry holding none
#: of them cannot be what an unwalked entry's pointer depends on (issue #608).
_GIT_DATA_NAMES = frozenset(
    {".git", "objects", "pack", "HEAD", "commondir", "gitdir", "refs", "packed-refs"}
)
#: An object store's own directories: an ``alternates`` line names the store
#: itself, whatever it is called, so these mark one under any name.
_OBJECT_STORE_DIRS = frozenset({"info", "pack"})
#: A loose object: ``<2 hex>/<38 hex>`` (SHA-1) or ``<2 hex>/<62 hex>`` (SHA-256).
_LOOSE_OBJECT = re.compile(r"[0-9a-f]{2}/(?:[0-9a-f]{38}|[0-9a-f]{62})")


def _holds_git_data(nodes: Iterable[Node]) -> bool:
    """True when any node is something a git pointer can lead into.

    A git name (:data:`_GIT_DATA_NAMES`), an object store's ``info/`` or
    ``pack/`` directory, or a loose object file inside a two-hex-character
    directory below the entry root (review of issue #608: a store of loose
    objects alone carries no git name).
    """
    for node in nodes:
        path = PurePosixPath(node.path)
        if path.name in _GIT_DATA_NAMES:
            return True
        if node.kind is NodeKind.DIRECTORY and path.name in _OBJECT_STORE_DIRS:
            return True
        if (
            node.kind is NodeKind.FILE
            and len(path.parts) >= 3
            and _LOOSE_OBJECT.fullmatch(f"{path.parent.name}/{path.name}")
        ):
            return True
    return False


@dataclass(frozen=True)
class _Dependencies:
    """What the pointer post-pass found across one root's entries."""

    rows: list[EntryRow]
    #: Why dependencies are unknown because a pointer could not be read; blocks the run.
    unknown: str
    depended_on: frozenset[str]
    #: Why entries holding git data are held because some entry was not walked to the end.
    deferred: str
    #: The entries that hold git data while ``deferred`` is set: held this run.
    exposed: frozenset[str]


_GITDIR_PREFIX = "gitdir:"
_ACTIONABLE = frozenset({Verdict.DISPOSABLE, Verdict.UNCERTAIN})
_DEPENDABLE = frozenset({Verdict.DISPOSABLE, Verdict.UNCERTAIN, Verdict.REFERENCED})


def _pointer_text(path: Path, prefix: str) -> str | None:
    """The single path a pointer file names, or None when it is not a readable pointer."""
    raw = read_small_regular_file(path)
    if raw is None:
        return None
    text = raw.decode("utf-8", errors="replace").strip()
    if prefix:
        if not text.startswith(prefix):
            return None
        text = text[len(prefix) :].strip()
    return text if text and "\n" not in text else None


def _entry_of(path: Path, root: Path) -> str | None:
    if path == root or not path_is_relative_to(path, root):
        return None
    return path_relative_to(path, root).parts[0]


def _entry_pointers(
    root: Path, resolved_root: Path, name: str, walk: Bounded[EntryStats]
) -> _Pointers:
    """Where entry ``name``'s ``.git``, ``commondir`` and ``alternates`` files point, outside itself.

    Every ``objects/info/alternates`` file in the entry is read, whatever
    repository holds it, and each line maps its lender to an entry (N1). Both the lexical and the resolved target are mapped to an entry; the pointer
    text itself is never reported, only the path of the file holding it.
    """
    if not walk.complete:
        return _Pointers(unwalked=True)
    nodes = {node.path for node in walk.value.nodes}
    holds_git_data = _holds_git_data(walk.value.nodes)
    into: set[tuple[str, str]] = set()
    unknown: list[str] = []
    for marker in walk.value.git_markers:
        path = root / marker
        try:
            info = os.lstat(path)
        except OSError:
            unknown.append(marker)
            continue
        if stat.S_ISDIR(info.st_mode):
            pointer_file, prefix = f"{marker}/commondir", ""
            if pointer_file not in nodes:
                continue
            base = path
        else:
            pointer_file, prefix, base = marker, _GITDIR_PREFIX, path.parent
        pointer = _pointer_text(root / pointer_file, prefix)
        if pointer is None:
            unknown.append(pointer_file)
            continue
        into.update(_into(root, resolved_root, name, base, pointer, pointer_file))
    for node in walk.value.nodes:
        if node.path == _ALTERNATES or node.path.endswith(f"/{_ALTERNATES}"):
            lines = _alternates_lines(root / node.path)
            if lines is None:
                unknown.append(node.path)
                continue
            objects = (root / node.path).parent.parent
            for line in lines:
                into.update(_into(root, resolved_root, name, objects, line, node.path))
    return _Pointers(tuple(sorted(into)), tuple(unknown), holds_git_data=holds_git_data)


#: A repository's list of other object stores it borrows from (N1).
_ALTERNATES = "objects/info/alternates"


def _alternates_lines(path: Path) -> list[str] | None:
    """Every object-store path an ``alternates`` file names; None when it cannot be read whole.

    Read as a small regular file, never through a link. Blank and ``#`` lines are
    skipped as git skips them; a C-quoted line (``"..."``) is not decoded, so the
    file is unknown rather than guessed at.
    """
    raw = read_small_regular_file(path)
    if raw is None:
        return None
    lines: list[str] = []
    for line in raw.decode("utf-8", errors="replace").splitlines():
        text = line.strip()
        if not text or text.startswith("#"):
            continue
        if text.startswith('"'):
            return None
        lines.append(text)
    return lines


def _into(
    root: Path, resolved_root: Path, name: str, base: Path, pointer: str, source: str
) -> set[tuple[str, str]]:
    """The other entries ``pointer`` (relative to ``base``) leads into, lexically or resolved."""
    lexical = Path(os.path.normpath(base / pointer))
    targets = {
        _entry_of(lexical, root),
        _entry_of(Path(os.path.realpath(lexical)), resolved_root),
    }
    return {(target, source) for target in targets if target and target != name}


def _with_dependencies(
    judged: list[tuple[EntryRow, _Pointers]], inherited: str = ""
) -> _Dependencies:
    """F-BYPS 2: protect an entry another entry's repository depends on.

    An unreadable pointer leaves every dependency unknown: each actionable row is
    STUCK and the reason blocks the run. An entry not walked to the end (issue #608)
    only defers: its pointers could lead into an entry holding git data, so each such
    actionable row is STUCK this run, while an entry holding none stays as judged.
    ``inherited`` is such a deferral from the root above, for a session directory whose
    own row was not walked to the end: its children are held the same way (#975 review).
    """
    dependents: dict[str, list[str]] = {}
    unknown: list[str] = []
    unwalked = [row.name for row, pointers in judged if pointers.unwalked]
    deferred = inherited
    if unwalked:
        more = f" (and {len(unwalked) - 1} more)" if len(unwalked) > 1 else ""
        deferred = (
            f"{unwalked[0]}{more} was not walked to the end and may point into an entry "
            "holding git data, so such entries are held this run"
        )
    exposed = frozenset(
        row.name for row, pointers in judged if deferred and pointers.holds_git_data
    )
    for _row, pointers in judged:
        unknown.extend(pointers.unknown)
        for target, source in pointers.into:
            dependents.setdefault(target, []).append(source)
    reason = ""
    if unknown:
        reason = (
            f"{len(unknown)} git pointer(s) unknown (first: {unknown[0]}), so which "
            "entries other entries depend on is unknown"
        )
    rows: list[EntryRow] = []
    for row, _pointers in judged:
        pointing = sorted(dependents.get(row.name, ()))
        if pointing and pending_verdict(row) in _DEPENDABLE:
            more = f" (and {len(pointing) - 1} more)" if len(pointing) > 1 else ""
            row = _overruled(
                row,
                Verdict.PROTECTED,
                f"another entry's repository depends on this one: {pointing[0]}{more}",
            )
        elif reason and pending_verdict(row) in _ACTIONABLE:
            # UNCERTAIN too: a repository's object store is never proved, so a
            # possible lender is UNCERTAIN, and an unread pointer may name it.
            row = _overruled(row, Verdict.STUCK, f"not judged: {reason}")
        elif row.name in exposed and pending_verdict(row) in _ACTIONABLE:
            row = _overruled(row, Verdict.STUCK, f"not judged: {deferred}")
        rows.append(row)
    return _Dependencies(rows, reason, frozenset(dependents), deferred, exposed)


@dataclass(frozen=True)
class _Parent:
    """What the root above a session directory knows about it."""

    resolved_root: Path
    relative_root: str | None
    references: ReferenceSet
    #: Names of the root's entries another entry's repository points into.
    depended_on: frozenset[str]


def _splits(root: Path, row: EntryRow) -> tuple[int, int] | None:
    """The identity of ``row`` when it is a real session directory that is not a repository.

    A repository at the session root keeps being judged whole (and held by
    :func:`_held_if_session`), so its children are never entries. None: not split.
    """
    if not is_session_dir_name(row.name) or row.kind is not NodeKind.DIRECTORY:
        return None
    identity = _identity(root / row.name)
    if isinstance(identity, _NoIdentity) or _is_repository(root / row.name):
        return None
    return identity


@dataclass(frozen=True)
class _NoIdentity:
    """Why a path has no directory identity; never equal to an ``(st_dev, st_ino)`` pair."""

    reason: str


def _identity(directory: Path) -> tuple[int, int] | _NoIdentity:
    """``(st_dev, st_ino)`` of a real directory by ``lstat``; why not, for anything else."""
    try:
        info = os.lstat(directory)
    except OSError as exc:
        return _NoIdentity(f"{directory} could not be read: {type(exc).__name__}")
    if not stat.S_ISDIR(info.st_mode):
        return _NoIdentity(f"{directory} is not a directory")
    return (info.st_dev, info.st_ino)


def _is_repository(directory: Path) -> bool:
    """A ``.git`` of any type, or the bare shape (``HEAD`` and ``objects``); ``lstat`` only."""
    return any(os.path.lexists(directory / name) for name in (".git", "HEAD", "objects"))


#: The manifest's in-flight replacement (``scratch_session._replace_file``).
_MANIFEST_TEMP_PREFIX = f".{MANIFEST_NAME}.tmp-"


def container_file(name: str) -> bool:
    """True for a session directory's own files, which are never its entries."""
    return name in (MANIFEST_NAME, KEEP_MARKER) or name.startswith(_MANIFEST_TEMP_PREFIX)


def _container_holds(
    root: Path,
    name: str,
    parent: _Parent,
    inputs: LivenessInputs,
    dependency_unknown: str,
    *,
    ignore_pids: frozenset[int] = frozenset(),
) -> _Container:
    """What holds every child of session directory ``name``, computed from the directory itself.

    Never read from the directory's own row: a row that is not due says only
    LIVE "within its TTL", which hides its keep marker and every protection.
    """
    holds: list[tuple[Verdict, str]] = []
    session = root / name
    if keep_marker_present(session, root):
        holds.append((Verdict.KEPT, "the session directory holds a keep marker"))
    holds.extend(
        (Verdict.LIVE, reason)
        for reason in session_hold_reasons(
            resolved=parent.resolved_root / name,
            relative=f"{parent.relative_root}/{name}" if parent.relative_root else None,
            cwds={pid: cwd for pid, cwd in inputs.cwds.items() if pid not in ignore_pids},
            commands=(*inputs.background.commands, *inputs.background.finished),
            process_texts={
                pid: text for pid, text in inputs.process_texts.items() if pid not in ignore_pids
            },
        )
    )
    if parent.references.root_sites:
        holds.append((Verdict.REFERENCED, "a tracked file names the root above the session"))
    if name in parent.depended_on:
        holds.append(
            (Verdict.PROTECTED, "another entry's repository depends on the session directory")
        )
    unproved = parent.references.unknown or dependency_unknown
    manifest = read_manifest(session)
    recorded = {} if manifest is None else manifest.entries
    ttls = {key: record.ttl_hours for key, record in recorded.items() if record.ttl_hours}
    return _Container(tuple(holds), unproved, ttls)


def _carried_down(row: EntryRow, container: _Container) -> EntryRow:
    """A child's row, overruled by the first container hold when it is actionable."""
    if pending_verdict(row) not in _ACTIONABLE:
        return row
    if container.holds:
        verdict, reason = container.holds[0]
        overruled = _overruled(row, verdict, reason)
        # Marked releasable only when every hold is LIVE and nothing is unproved: a
        # LIVE first in line must never hide a PROTECTED or REFERENCED hold (N846).
        only_live = all(held is Verdict.LIVE for held, _ in container.holds)
        if only_live and not container.unproved:
            return dataclasses.replace(overruled, held_by_container=True)
        return overruled
    if container.unproved:
        return _overruled(row, Verdict.STUCK, f"not judged: {container.unproved}")
    return row


def _clock(
    name: str,
    ttl_hours: int,
    max_lifetime_hours: int,
    now: float,
    container: _Container | None,
    birth: float | None,
) -> _EntryClock:
    """The entry's clock: a session child's recorded TTL is used when longer, up to the backstop."""
    lifetime = max(max_lifetime_hours, ttl_hours)
    recorded = container.recorded_ttl.get(name, 0) if container else 0
    return _EntryClock(min(max(ttl_hours, recorded), lifetime), lifetime, now, birth)


def _entry_births(root: Path, names: list[str], notes: list[str]) -> dict[str, float | None]:
    """When each entry was created, from the filesystem; None where it cannot say.

    Read by ``statx`` without following a link. Feeds the maximum-lifetime
    backstop (Plan 00646): past ``max_lifetime_hours`` from birth an entry is
    due however fresh its mtimes, and is still never acted on while LIVE. A birth that cannot be read is
    reported on ``notes`` by name: that entry is judged on its mtimes alone.
    """
    births: dict[str, float | None] = {}
    try:
        root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    except OSError as exc:
        notes.append(f"{root}: unreadable ({exc}), so no entry's birth time is known")
        return dict.fromkeys(names)
    try:
        for name in names:
            try:
                stamp = birth_stamp(root_fd, name)
            except OSError as exc:
                notes.append(f"{name}: no birth time readable ({exc}); judged on its mtimes")
                births[name] = None
                continue
            births[name] = None if stamp is None else stamp.birth_ns / _NANOSECONDS_PER_SECOND
    finally:
        os.close(root_fd)
    return births


#: Why a session directory is never acted on as one entry (Task 4.3).
SESSION_HELD_REASON = (
    "session directory: a container whose children are the entries, never packed as one"
)

#: Why a session name walked as a directory, then found otherwise, is held.
SESSION_CHANGED_REASON = (
    "session directory walked as a directory but no longer a directory: held, it changed"
)


def _held_if_session(root: Path, row: EntryRow) -> EntryRow:
    """A real session directory's actionable row, made STUCK so ``--apply`` never packs it whole.

    It is still walked and judged as one entry first, so its git pointers keep
    protecting the entries they lead into. A link or a file the walk saw with
    the name is an ordinary entry. One walked as a directory that the second
    ``lstat`` cannot read, or finds no longer a directory, is held too (fail
    closed): it changed under the sweep.
    """
    if (
        not is_session_dir_name(row.name)
        or row.kind is not NodeKind.DIRECTORY
        or pending_verdict(row) not in _ACTIONABLE
    ):
        return row
    try:
        info = os.lstat(root / row.name)
    except OSError:
        return _overruled(row, Verdict.STUCK, SESSION_HELD_REASON)
    if not stat.S_ISDIR(info.st_mode):
        return _overruled(row, Verdict.STUCK, SESSION_CHANGED_REASON)
    return _overruled(row, Verdict.STUCK, SESSION_HELD_REASON)


def _overruled(row: EntryRow, verdict: Verdict, reason: str) -> EntryRow:
    """``row`` with a new verdict; its proofs and any filing proposal no longer hold.

    A row held by its TTL alone keeps showing LIVE; the overrule lands on its
    ``ttl_hold``, so pressure mode sees it.
    """
    if row.ttl_hold is not None:
        return dataclasses.replace(
            row,
            ttl_hold=verdict,
            ttl_hold_proofs=(),
            ttl_hold_reasons=(reason,),
            reasons=(*row.reasons, reason),
        )
    return dataclasses.replace(
        row,
        verdict=verdict,
        reasons=(reason, *row.reasons),
        proofs=(),
        filing_destination="",
        filing_command="",
    )


def _tracked_by_entry(
    project_git: ProjectGit | None, project_root: Path, relative_root: str | None
) -> dict[str, tuple[str, ...]] | None:
    """Tracked paths under the root by entry name; None when they could not be listed."""
    if project_git is None or relative_root is None:
        return None
    result = project_git.runner(project_root, "ls-files", "-z", "--", relative_root)
    if result.returncode != 0:
        return None
    by_entry: dict[str, list[str]] = {}
    prefix = f"{relative_root}/"
    for path in filter(None, result.stdout.split("\0")):
        if not path.startswith(prefix):
            return None
        rel = path[len(prefix) :]
        by_entry.setdefault(rel.split("/", 1)[0], []).append(rel)
    return {name: tuple(paths) for name, paths in by_entry.items()}


@dataclass(frozen=True)
class _EntryGit:
    """The project's git, and the entry's paths the project tracks (None: unknown)."""

    project: ProjectGit | None
    tracked: tuple[str, ...] | None
    hashing: HashBudget
    references: References
    #: Classify a young entry's repositories too (a merged worktree's evacuation only).
    classify_young: bool = False


@dataclass(frozen=True)
class _Filing:
    """What a filing proposal needs, built once per sweep."""

    plans: PlanIndex
    project_root: Path
    relative_root: str | None
    max_bytes: int


@dataclass(frozen=True)
class _EntryClock:
    """The root's TTL, the lifetime backstop (never shorter than the TTL), now, and the birth."""

    ttl_hours: int
    max_lifetime_hours: int
    now: float
    #: The entry's filesystem birth time (seconds); None when the filesystem has none.
    birth: float | None = None


def _judge_entry(
    root: Path,
    resolved_root: Path,
    relative_root: str | None,
    name: str,
    clock: _EntryClock,
    budget: WalkBudget,
    inputs: LivenessInputs,
    scandir: ScandirFn,
    git: _EntryGit,
    filing: _Filing,
) -> tuple[EntryRow, _Pointers]:
    now = clock.now
    walk = walk_entry(root, name, now=now, budget=budget, scandir=scandir)
    stats = walk.value
    age = entry_age(
        stats,
        now=now,
        ttl_hours=clock.ttl_hours,
        max_lifetime_hours=clock.max_lifetime_hours,
        birth=clock.birth,
    )
    entry_path = resolved_root / name
    relative = f"{relative_root}/{name}" if relative_root else None
    hold_idle = _quiet_seconds(stats, age.age_seconds, now) if walk.complete else None
    liveness = entry_liveness(
        entry_path,
        relative=relative,
        root_ctime_ns=stats.root_ctime_ns,
        birth=clock.birth,
        inputs=inputs,
        idle_seconds=hold_idle,
    )
    released = (
        finished_released(inputs, hold_idle)
        and finished_commands_name(inputs.background.finished, entry_path, relative)
        and not inputs.background.error
    )
    repos: RepoFindings | None = None
    # A young entry's repositories are classified only for a merged worktree's
    # evacuation, so its ``ttl_hold`` says what it would be when due; plain pressure
    # mode keeps a young repository STUCK "not classified", never eligible (N846).
    needs_git = not liveness and (age.due or git.classify_young) and walk.complete
    if needs_git and git.project is not None:
        repos = classify_entry(
            root,
            name,
            nodes=tuple(node.path for node in stats.nodes),
            markers=stats.git_markers,
            project=git.project,
        )
    judgement = judge(
        walk,
        age=age,
        liveness=liveness,
        references=git.references,
        repos=repos,
        tracked=git.tracked,
        liveness_unknown=liveness_unknown_reason(inputs)
        or (lifetime_hold_reason(inputs) if age.lifetime_only else ""),
        keep_reason=_keep_reason(root, stats),
    )
    if judgement.verdict is Verdict.UNCERTAIN:
        judgement = _with_p3(root, walk, age, repos, git, judgement)
    releasable = repos.releasable_worktrees if repos is not None else ()
    if releasable and judgement.verdict in _ACTIONABLE:
        judgement = dataclasses.replace(judgement, reasons=(*judgement.reasons, RELEASE_REASON))
    proposal = propose(
        name,
        kind=stats.kind,
        size=stats.apparent_bytes,
        verdict=judgement.verdict,
        protection=_protection(judgement.verdict, repos, git.tracked),
        plans=filing.plans,
        project_root=filing.project_root,
        relative_root=filing.relative_root,
        max_bytes=filing.max_bytes,
    )
    row = EntryRow(
        name=name,
        kind=stats.kind,
        verdict=judgement.verdict,
        reasons=judgement.reasons,
        proofs=judgement.proofs,
        repository=judgement.repository,
        git_markers=judgement.git_markers,
        walk_complete=walk.complete,
        directories=stats.directories,
        files=stats.files,
        bytes=stats.bytes,
        age_hours=round(age.age_seconds / _SECONDS_PER_HOUR, 1),
        due=age.due,
        lifetime_only=age.lifetime_only,
        uncovered=judgement.uncovered,
        uncovered_count=judgement.uncovered_count,
        filing_destination=proposal.destination if proposal else "",
        filing_command=proposal.command if proposal else "",
        ttl_hold=judgement.ttl_hold,
        ttl_hold_proofs=judgement.ttl_hold_proofs,
        ttl_hold_reasons=judgement.ttl_hold_reasons,
        idle_seconds=age.age_seconds,
        released_by_finished=released,
        releasable_worktrees=releasable,
        plain_nodes=judgement.plain_nodes,
        plain_why=judgement.plain_why,
    )
    return row, _entry_pointers(root, resolved_root, name, walk)


#: What an entry a scoped sweep only walked reads as: held, and never acted on.
UNJUDGED_REASON = "not judged: outside the entries this run judges (walked for git pointers only)"


def _walked_for_pointers(
    root: Path,
    resolved_root: Path,
    name: str,
    now: float,
    budget: WalkBudget,
    scandir: ScandirFn,
    records: PointerRecords | None = None,
) -> tuple[EntryRow, _Pointers]:
    """Walk entry ``name`` for its git pointers alone (a scoped sweep, GitHub #1051).

    No liveness, age, git or reference reading: the entry is a STUCK placeholder, so nothing
    acts on it, and its pointers still protect (or, unread or unwalked, hold) the entries
    that are judged. The walk and its budget are the ones a judged entry gets.

    ``records`` (Plan 00671 Task 2.6) spares the walk of an entry that is only KEPT: the caller
    passes it for no entry that holds a judged one. A young record of an unchanged entry root
    stands in for the walk; a complete, clean walk is recorded for the next run.
    """
    key = str(root)
    info = _lstat_or_none(root / name) if records is not None else None
    if records is not None and info is not None:
        found = records.lookup(key, name, info, now)
        if found is not None:
            return _placeholder_from_record(name, found)
    walk = walk_entry(root, name, now=now, budget=budget, scandir=scandir)
    stats = walk.value
    pointers = _entry_pointers(root, resolved_root, name, walk)
    if (
        records is not None
        and info is not None
        and walk.complete
        and stats.kind in (NodeKind.DIRECTORY, NodeKind.FILE)
        and not pointers.unknown
    ):
        records.store(
            key,
            name,
            PointerRecord(
                ino=info.st_ino,
                mtime_ns=info.st_mtime_ns,
                ctime_ns=info.st_ctime_ns,
                recorded_at=now,
                kind=stats.kind.value,
                git_markers=stats.git_markers,
                directories=stats.directories,
                files=stats.files,
                bytes=stats.bytes,
                into=pointers.into,
                holds_git_data=pointers.holds_git_data,
            ),
        )
    return _placeholder_row(name, stats, walk.complete), pointers


def _lstat_or_none(path: Path) -> os.stat_result | None:
    """``lstat`` of ``path``; None when it cannot be read (then there is no record to trust)."""
    try:
        return os.lstat(path)
    except OSError as exc:
        log_and_continue(
            _LOG, exc, reason=f"{path}: not recorded, walked live", level=logging.DEBUG
        )
        return None


def _placeholder_from_record(name: str, record: PointerRecord) -> tuple[EntryRow, _Pointers]:
    """The placeholder row and pointers a young record of an unchanged entry stands for."""
    row = _placeholder_row(
        name,
        EntryStats(
            name=name,
            kind=NodeKind(record.kind),
            root_ctime_ns=record.ctime_ns,
            directories=record.directories,
            files=record.files,
            bytes=record.bytes,
            git_markers=record.git_markers,
        ),
        True,
    )
    return row, _Pointers(record.into, (), holds_git_data=record.holds_git_data)


def _placeholder_row(name: str, stats: EntryStats, walk_complete: bool) -> EntryRow:
    """The STUCK row an entry a scoped sweep only walked gets."""
    return EntryRow(
        name=name,
        kind=stats.kind,
        verdict=Verdict.STUCK,
        reasons=(UNJUDGED_REASON,),
        proofs=(),
        repository=RepositoryMarker.UNKNOWN,
        git_markers=stats.git_markers,
        walk_complete=walk_complete,
        directories=stats.directories,
        files=stats.files,
        bytes=stats.bytes,
        age_hours=0.0,
        due=False,
        uncovered=(),
        uncovered_count=0,
        judged=False,
    )


def _quiet_seconds(stats: EntryStats, age_seconds: float, now: float) -> float:
    """Seconds nothing in the entry has changed, by mtime or ctime (never negative).

    The newest ctime across the whole walk is read too: a write that keeps the old
    mtime (``rsync -a``, ``cp -p``) still moves the ctime of what it wrote.
    """
    since_ctime = max(0.0, now - stats.newest_ctime_ns / _NANOSECONDS_PER_SECOND)
    return min(age_seconds, since_ctime)


#: The most of a ``.scratch-keep`` file read for its reason.
_KEEP_REASON_BYTES = 512


def _keep_reason(root: Path, stats: EntryStats) -> str:
    """The first line of the entry's keep marker, printable; "" when absent or unreadable.

    The marker's presence is decided from the walk; this only reads its reason,
    without following a link, so an unreadable marker still keeps the entry.
    """
    if not has_keep_marker(stats):
        return ""
    raw = read_small_regular_file(root / stats.name / KEEP_MARKER, _KEEP_REASON_BYTES)
    if raw is None:
        return ""
    first = raw.decode("utf-8", errors="replace").split("\n", 1)[0].strip()
    return _printable(first)


def _protection(
    verdict: Verdict, repos: RepoFindings | None, tracked: tuple[str, ...] | None
) -> Protection:
    """Why a PROTECTED entry is protected, in the order ``judge`` decides it."""
    if verdict is not Verdict.PROTECTED:
        return Protection.NONE
    if repos is not None and repos.protected:
        return Protection.REPOSITORY
    return Protection.TRACKED if tracked else Protection.NONE


def _with_p3(
    root: Path,
    walk: Bounded[EntryStats],
    age: EntryAge,
    repos: RepoFindings | None,
    git: _EntryGit,
    judgement: Judgement,
) -> Judgement:
    """Re-judge an UNCERTAIN entry once its uncovered regular files are hashed (P3).

    Nothing is hashed when the remote-held blob set is unknown, or when an
    uncovered node is not a regular file (the entry stays UNCERTAIN whatever
    the hashes say). The walk's node list bounds what is read.
    """
    blobs = git.project.remote_blobs if git.project is not None else None
    length = blob_length(blobs)
    if blobs is None or length is None:
        return judgement
    nodes = uncovered_nodes(walk.value.nodes, repos)
    if nodes is None or any(node.kind is not NodeKind.FILE for node in nodes):
        return judgement
    held: set[str] = set()
    for node in nodes:
        if not git.hashing.take(node.size):
            return judgement
        if blob_id(root / node.path, sha_length=length) in blobs:
            held.add(node.path)
    if len(held) < len(nodes):
        return judgement
    return judge(
        walk,
        age=age,
        liveness=(),
        references=git.references,
        repos=repos,
        tracked=git.tracked,
        p3=frozenset(held),
    )


def _printable(text: str) -> str:
    return "".join(char if char.isprintable() else f"\\x{ord(char):02x}" for char in text)


def _counts(report: SweepReport) -> dict[str, int]:
    counted = Counter(row.verdict for row in report.rows)
    return {verdict.value: counted[verdict] for verdict in Verdict if counted[verdict]}


def render_table(report: SweepReport, *, max_listed: int) -> list[str]:
    """The report as text, at most ``max_listed`` entry rows."""
    lines = [f"Scratch sweep of {_printable(report.root)} (dry run: nothing was changed)"]
    if not report.complete:
        lines.append("INCOMPLETE: " + "; ".join(report.incomplete_reasons))
    counts = _counts(report)
    summary = ", ".join(f"{verdict} {count}" for verdict, count in counts.items())
    lines.append(f"Entries: {len(report.rows)}" + (f" ({summary})" if summary else ""))
    if report.not_evaluated:
        lines.append("Not evaluated in this phase: " + ", ".join(report.not_evaluated))
    lines.extend(f"Note: {note}" for note in report.notes)
    for sub in report.sessions:
        lines.append("")
        lines.extend(render_table(sub, max_listed=max_listed))
    if not report.rows:
        return lines
    ordered = sorted(report.rows, key=lambda row: (_TABLE_ORDER.index(row.verdict), row.name))
    lines.append("")
    lines.append(
        f"{'ENTRY':<32} {'VERDICT':<10} {'AGE_H':>7} {'DIRS':>6} {'FILES':>7} "
        f"{'BYTES':>11} {'PROOFS':<9} REPOSITORY / REASON"
    )
    for row in ordered[:max_listed]:
        proofs = ",".join(proof.value for proof in row.proofs) or "-"
        detail = "; ".join(
            [_REPOSITORY_LABEL[row.repository], *(_printable(reason) for reason in row.reasons)]
        )
        lines.append(
            f"{_printable(row.name):<32} {row.verdict.value:<10} {row.age_hours:>7.1f} "
            f"{row.directories:>6} {row.files:>7} {row.bytes:>11} {proofs:<9} {detail}"
        )
    hidden = len(ordered) - max_listed
    if hidden > 0:
        lines.append(f"... and {hidden} more (--json lists every entry)")
    lines.extend(_render_filing(ordered, max_listed=max_listed))
    return lines


def _render_filing(ordered: list[EntryRow], *, max_listed: int) -> list[str]:
    """The "Filing proposals" section: a suggestion per row, nothing acted on."""
    proposed = [row for row in ordered if row.filing_destination]
    if not proposed:
        return []
    lines = ["", "Filing proposals (suggestions only: nothing is moved by the sweep)"]
    for row in proposed[:max_listed]:
        lines.append(f"{_printable(row.name)}: {_printable(row.filing_destination)}")
        if row.filing_command:
            lines.append(f"    {row.filing_command}")
    hidden = len(proposed) - max_listed
    if hidden > 0:
        lines.append(f"... and {hidden} more proposal(s) (--json lists every entry)")
    return lines


def _row_json(row: EntryRow) -> dict[str, Any]:
    document: dict[str, Any] = {}
    for key, value in vars(row).items():
        if key == "plain_nodes":
            document["plain_node_count"] = len(value)
        elif isinstance(value, enum.Enum):
            document[key] = value.value
        elif isinstance(value, tuple):
            document[key] = [item.value if isinstance(item, enum.Enum) else item for item in value]
        else:
            document[key] = value
    return document


def report_json(report: SweepReport) -> dict[str, Any]:
    """The report as a JSON-ready document, every row included."""
    return {
        "root": report.root,
        "dry_run": True,
        "complete": report.complete,
        "incomplete_reasons": list(report.incomplete_reasons),
        "notes": list(report.notes),
        "not_evaluated": list(report.not_evaluated),
        "counts": _counts(report),
        "entries": [_row_json(row) for row in report.rows],
        "sessions": [report_json(sub) for sub in report.sessions],
    }


__all__ = [
    "NO_CWDS_NOTE",
    "P3_BUDGET_NOTE",
    "P3_MAX_BYTES",
    "P3_MAX_FILES",
    "EntryRow",
    "HashBudget",
    "SweepReport",
    "blocking_reasons",
    "deferred_entries",
    "pending_verdict",
    "render_table",
    "report_json",
    "run_sweep",
]
