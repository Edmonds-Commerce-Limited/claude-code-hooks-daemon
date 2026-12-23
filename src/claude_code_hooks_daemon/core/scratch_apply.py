"""The expired-scratch apply core: classify, delete what is due, return what happened.

``hooks-daemon housekeeping --run scratch-sweep-apply`` and the automatic branch-hygiene
run (Plan 00656 Task 2.8) both call :func:`apply_expired_scratch`. It prints nothing: the
per-entry lines go to the ``emit`` callable the caller passes (the CLI passes ``print``,
the hygiene run passes nothing), and everything else comes back in a
:class:`ScratchApplyResult`.

Scratch is deleted outright, never archived (Plan 00657). Every guard of the sweep still
decides what is due: the TTL, a ``.scratch-keep`` marker, an entry in use (a process's
working directory, a held-open path or a recorded background command), the session
directory this session owns, and the ``scratch`` config (a root whose TTL is ``"*"`` is
never cleared).
"""

from __future__ import annotations

import datetime
import logging
import os
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from claude_code_hooks_daemon.config.models import Config
from claude_code_hooks_daemon.daemon.install_layout import get_untracked_dir
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.path_containment import path_relative_to

if TYPE_CHECKING:
    from claude_code_hooks_daemon.core.scratch_pointer_records import PointerRecords
    from claude_code_hooks_daemon.core.scratch_store_view import StoreStatus
    from claude_code_hooks_daemon.utils.git_repo import WorktreeRecord

logger = logging.getLogger(__name__)

#: ``scratch-sweep``'s default budget: the whole run, not one entry (Plan 00627 Task 1.7).
SCRATCH_SWEEP_DEFAULT_SECONDS: Final[float] = 300.0
SCRATCH_SWEEP_DEFAULT_MAX_INODES: Final[int] = 5_000_000
#: The automatic branch-hygiene run's budget: a daemon thread every few minutes, so seconds
#: and a bounded inode count, not the CLI's. A walk cut short resumes from the walk cursor.
SCRATCH_AUTO_APPLY_SECONDS: Final[float] = 5.0
SCRATCH_AUTO_APPLY_MAX_INODES: Final[int] = 100_000
#: The fraction of that deadline one entry may spend, so a large entry first in the rotation
#: cannot starve its siblings. An entry that reaches it is STUCK and names the CLI sweep.
#: A constant, not config. The CLI sweep has no such cap.
SCRATCH_AUTO_APPLY_ENTRY_SHARE: Final[float] = 0.25
#: The label the apply's own lines carry.
APPLY_LABEL: Final[str] = "scratch-sweep-apply"


@dataclass(frozen=True)
class ScratchApplyResult:
    """What one apply did. ``refusal`` non-empty means it refused and removed nothing."""

    refusal: str = ""
    #: Entries removed, relative to the sweep root (``session/entry`` for a session child).
    removed: tuple[str, ...] = ()
    deleted: int = 0
    freed_bytes: int = 0
    #: ``(entry, reason)`` for each due entry left alone at the last moment.
    skipped: tuple[tuple[str, str], ...] = ()
    #: ``"<entry>: <why>"`` for each removal that was refused.
    errors: tuple[str, ...] = ()
    #: Empty session directories removed.
    empty_sessions: tuple[str, ...] = ()
    #: ``(root label, entries removed)`` for each root judged: ``"."`` is the main checkout's
    #: own scratch, a linked worktree is named by its directory.
    roots: tuple[tuple[str, int], ...] = ()
    #: Entries moved into the hold store instead of being deleted (GitHub #1060); nothing was
    #: removed for these, and ``held_bytes`` is their total size.
    held: tuple[str, ...] = ()
    held_bytes: int = 0
    #: ``(entry, reason)`` for each entry this run did not walk to the end: never judged, never
    #: removed. The reason names the CLI sweep, which walks it whole.
    stuck: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class ScratchSources:
    """Where ``scratch-sweep`` reads its facts; each method reads them FRESH."""

    repo: Path
    config: Config
    budget_seconds: float
    max_inodes: int
    scandir: Callable[[str], Any]
    wall_clock: Callable[[], float]
    budget_clock: Callable[[], float]
    process_cwds: Callable[[], Mapping[int, Path]] | None
    git_runner: Callable[..., Any] | None
    #: The main checkout, which alone holds the archive store; ``None`` means ``repo``.
    store_checkout: Path | None = None
    #: Other checkouts' background records that may name this root (an evacuation).
    extra_background: tuple[Path, ...] = ()
    #: Classify a young entry's repositories too (a merged worktree's evacuation, N846).
    classify_young_repos: bool = False
    #: A merged worktree's evacuation: an unreadable git pointer is a note, not a refusal of the sweep (N859).
    evacuating: bool = False
    #: When set, ``cwds`` reads the process table through it, so a run reads it once.
    shared_reading: Any = None
    #: A :class:`~claude_code_hooks_daemon.core.scratch_progress.SweepProgress`: each
    #: classification writes progress lines through it (issue #617). None: silent.
    progress: Any = None
    #: A :class:`~claude_code_hooks_daemon.core.scratch_walk_cursor.WalkCursor`: every
    #: classification of the run starts its walk where the last APPLY pass was cut short
    #: (issue #617). Only the apply core records the next start. None: start at the beginning.
    walk_cursor: Any = None
    #: ``scratch retire``: judge the caller's own session directory's entries now. The
    #: minimum age is dropped and the processes waiting on the retiring one (its parent
    #: chain) no longer hold the session directory itself; every other process, an entry's
    #: own liveness (including a waiting process's open file or cwd inside the entry) and
    #: every other rung of the verdict still apply.
    retiring: bool = False
    #: The process table the hold reads (tests); None is ``/proc``.
    hold_proc_root: Path | None = None
    #: Bytes moved into the hold store so far in this pass. One list, shared by every root's
    #: copy of these sources (``dataclasses.replace`` keeps the reference), so the per-pass
    #: budget ``scratch.hold_pass_max_bytes`` spans the main root and every worktree.
    hold_moved: list[int] = field(default_factory=list)
    #: ``scratch retire``: the caller's session directory's name. The classification walks
    #: it first and on budgets of its own, so other sessions spending the shared budget
    #: cannot leave it unjudged (GitHub #975). None: every entry shares the budget.
    priority_session: str | None = None
    #: ``scratch retire``: the entries of ``priority_session`` it judges (GitHub #1051). Every
    #: other entry is only walked for the git pointers that could protect these. None: the
    #: whole root is judged.
    scoped_entries: frozenset[str] | None = None
    #: ``scratch retire``: a :class:`~claude_code_hooks_daemon.core.scratch_pointer_records.PointerRecords`
    #: that spares the pointer walk of the entries it keeps (Plan 00671 Task 2.6). Only read
    #: with ``scoped_entries``; None: every entry is walked.
    pointer_records: PointerRecords | None = None
    #: The process table and our pid, when not the real ones (tests).
    proc_root: Path | None = None
    own_pid: int | None = None
    #: ``scratch retire --worktree``: object stores whose every commit the project's own
    #: history holds are not kept back (see ``ProjectGit.release_landed_objects``).
    release_landed_objects: bool = False
    #: The fraction of the walk deadline one entry may spend (the daemon's automatic pass);
    #: None: an entry may spend all of it, as the CLI does.
    entry_share: float | None = None

    def with_shared_reading(self) -> ScratchSources:
        """These sources, reading the process table once per run (:class:`SharedReading`)."""
        import dataclasses

        from claude_code_hooks_daemon.core.scratch_archive_facts import SharedReading

        fresh = dataclasses.replace(self, shared_reading=None)
        return dataclasses.replace(self, shared_reading=SharedReading(fresh.cwds, self.wall_clock))

    def discard_shared_reading(self) -> None:
        """Make the next process-table read fresh (a no-op when nothing is shared)."""
        if self.shared_reading is not None:
            self.shared_reading.discard()

    def container_live(self, root: Path, relative_root: str, session: str) -> bool:
        """True when session directory ``session`` holds every child, by the sweep's own rule."""
        from claude_code_hooks_daemon.core.scratch_archive_facts import container_in_use

        return container_in_use(
            session,
            root=root,
            relative_root=relative_root,
            reading=self.cwds(),
            background=self.background(),
        )

    @property
    def store_path(self) -> Path:
        """The archive store's directory, in the main checkout."""
        return (self.store_checkout or self.repo) / "untracked" / "scratch-archive"

    @property
    def background_file(self) -> Path:
        """The background tracker's record file."""
        return get_untracked_dir(self.repo) / "background-processes.jsonl"

    def background(self) -> Any:
        """Every background record file merged; an error in any one is an error of all."""
        from claude_code_hooks_daemon.core.scratch_liveness import (
            BackgroundRecords,
            read_background_records,
        )

        max_age = self.config.scratch.background_record_max_age_hours
        release = self.config.scratch.finished_quiet_seconds is not None
        readings = [
            read_background_records(
                path,
                now=self.wall_clock(),
                max_age_hours=max_age,
                release_finished=release,
            )
            for path in (self.background_file, *self.extra_background)
        ]
        return BackgroundRecords(
            commands=tuple(command for reading in readings for command in reading.commands),
            error="; ".join(reading.error for reading in readings if reading.error),
            finished=tuple(command for reading in readings for command in reading.finished),
        )

    def now(self) -> datetime.datetime:
        """The wall clock as an aware datetime."""
        return datetime.datetime.fromtimestamp(self.wall_clock(), datetime.UTC)

    def retention_hours(self) -> dict[str, float]:
        """Archive retention per verdict, in hours."""
        archive = self.config.scratch.archive
        return {
            "DISPOSABLE": float(archive.disposable_hours),
            "UNCERTAIN": float(archive.uncertain_hours),
        }

    def cwds(self) -> Any:
        """The process table's working directories, read fresh (or through the shared reading)."""
        from claude_code_hooks_daemon.core.scratch_liveness import (
            ProcessCwdReading,
            checkout_owner_uids,
            read_process_cwds,
        )

        if self.shared_reading is not None:
            return self.shared_reading()
        if self.process_cwds is not None:
            return ProcessCwdReading(self.process_cwds(), ())
        owners = checkout_owner_uids(self.repo, self.repo / "untracked" / "scratch")
        if not self.retiring:
            return read_process_cwds(checkout_owners=owners)
        return read_process_cwds(
            proc_root=self._proc_root(), own_pid=self._own_pid(), checkout_owners=owners
        )

    def _proc_root(self) -> Path:
        from claude_code_hooks_daemon.core.scratch_liveness import PROC_ROOT

        return PROC_ROOT if self.proc_root is None else self.proc_root

    def _own_pid(self) -> int:
        return os.getpid() if self.own_pid is None else self.own_pid

    def waiting_pids(self) -> frozenset[int]:
        """The processes blocked on this one, whose hold on a session directory is ignored.

        Only ``scratch retire`` has any: its ancestor chain (the shell waiting on it, cd'd
        into the session directory). The sweep has none.
        """
        from claude_code_hooks_daemon.core.scratch_liveness import ancestor_pids

        if not self.retiring:
            return frozenset()
        return ancestor_pids(self._own_pid(), proc_root=self._proc_root())

    def project_git(self, scan_cache: Any = None) -> Any:
        """The project's git view the sweep judges repositories against.

        ``scan_cache`` is a :class:`~claude_code_hooks_daemon.core.scratch_repos.ScanCache`
        the caller shares across the classifications of ONE dry report. None builds a fresh
        one, so the apply and daemon paths never carry a cache from one classification to
        the next.
        """
        import dataclasses

        from claude_code_hooks_daemon.core.scratch_repos import ScanCache, build_project_git
        from claude_code_hooks_daemon.utils.git_repo import run_git
        from claude_code_hooks_daemon.utils.git_sync import resolve_remote_default_branch

        project = build_project_git(
            self.repo,
            remote=self.config.branches.remote,
            default_branch=resolve_remote_default_branch(self.config.branches, self.repo),
            runner=self.git_runner or run_git,
            scan_cache=ScanCache() if scan_cache is None else scan_cache,
        )
        return dataclasses.replace(project, release_landed_objects=self.release_landed_objects)

    def classify(self, sweep_root: Any, scan_cache: Any = None) -> Any:
        """One fresh classification: clock, process cwds, background records and git.

        ``scan_cache`` is passed only by the dry report, to share git's answers across its roots.
        """
        from claude_code_hooks_daemon.core import scratch_sweep
        from claude_code_hooks_daemon.core.scratch_liveness import LivenessInputs
        from claude_code_hooks_daemon.core.scratch_walk import WalkBudget

        now = self.wall_clock()
        reading = self.cwds()
        if self.progress is not None:
            self.progress.note(
                f"read {len(reading.cwds)} process working directories "
                f"({len(reading.unreadable)} unreadable, "
                f"{len(reading.unreadable_own)} of our own set apart, "
                f"{reading.skipped_other_users} of other users skipped)"
            )
        resume_from = (
            None if self.walk_cursor is None else self.walk_cursor.start(str(sweep_root.path))
        )
        inputs = LivenessInputs(
            cwds=reading.cwds,
            background=self.background(),
            min_age_minutes=0 if self.retiring else self.config.scratch.min_age_minutes,
            now=now,
            unreadable_pids=reading.unreadable,
            unreadable_own_pids=reading.unreadable_own,
            process_names=reading.names,
            open_paths=reading.open_paths,
            process_texts=reading.texts,
            skipped_other_users=reading.skipped_other_users,
            finished_quiet_seconds=self.config.scratch.finished_quiet_seconds,
            own_tree=self.waiting_pids(),
            retiring=self.retiring,
        )

        def fresh_budget() -> WalkBudget:
            return WalkBudget(
                seconds=self.budget_seconds,
                max_inodes=self.max_inodes,
                clock=self.budget_clock,
                entry_share=self.entry_share,
            )

        return scratch_sweep.run_sweep(
            sweep_root,
            config=self.config.scratch,
            now=now,
            budget=fresh_budget(),
            inputs=inputs,
            project_root=self.repo,
            project_git=self.project_git(scan_cache),
            scandir=self.scandir,
            plan_dir=self.config.plan_workflow.directory,
            classify_young_repos=self.classify_young_repos,
            evacuating=self.evacuating,
            resume_from=resume_from,
            progress=self.progress,
            ignore_pids=self.waiting_pids(),
            priority_session=self.priority_session,
            priority_budget=None if self.priority_session is None else fresh_budget,
            scoped_entries=self.scoped_entries,
            pointer_records=self.pointer_records if self.scoped_entries is not None else None,
        )


def project_config(repo: Path) -> Config:
    """``repo``'s own config, found by the daemon's file names and order; defaults when none.

    Only ``repo/.claude`` is searched, never a parent: the root was named
    explicitly. A config that exists but cannot be read raises, so a caller
    that removes files can refuse rather than act on default TTLs.

    Raises:
        OSError: The config file could not be read.
        ValueError: The config file is not valid.
    """
    from claude_code_hooks_daemon.config.models import PROJECT_CONFIG_FILE_NAMES
    from claude_code_hooks_daemon.utils.path_predicates import path_exists

    for name in PROJECT_CONFIG_FILE_NAMES:
        path = repo / ".claude" / name
        # An unreadable path counts as present, so the load below fails and the caller refuses.
        if path_exists(path, unreadable_means=True):
            return Config.load(path)
    return Config()


def scratch_store_status(store_path: Path, retention_hours: Mapping[str, float]) -> StoreStatus:
    """The archive store's status for the inventory; no store holds no archives and nothing torn."""
    from claude_code_hooks_daemon.core.scratch_archive import StoreAbsent
    from claude_code_hooks_daemon.core.scratch_archive_status import read_status
    from claude_code_hooks_daemon.core.scratch_store_view import StoreStatus

    try:
        return read_status(store_path, retention_hours)
    except StoreAbsent:
        return StoreStatus(archives=(), torn=False)


def scratch_relative_root(sources: ScratchSources, sweep_root: Any) -> tuple[Path, str]:
    """``(resolved sweep root, its path relative to the project)``."""
    resolved = Path(sweep_root.path).resolve()
    return resolved, path_relative_to(resolved, sources.repo.resolve()).as_posix()


def registered_worktrees(
    repo: Path, runner: Callable[..., Any] | None = None
) -> tuple[tuple[WorktreeRecord, ...], str]:
    """``(records, "")`` of ``git worktree list --porcelain``, the main checkout first.

    On a failed listing, ``((), why)``. The one reader both the sweep's worktree walk and the
    worktree disposal share, so they cannot disagree about what git said.
    """
    from claude_code_hooks_daemon.utils.git_repo import parse_worktree_porcelain, run_git

    listing = (runner or run_git)(repo, "worktree", "list", "--porcelain")
    if listing.returncode != 0:
        return (), f"git worktree list failed: {listing.stderr.strip()}"
    return parse_worktree_porcelain(listing.stdout), ""


def linked_worktree_scratch_roots(repo: Path, config: Config) -> list[tuple[Path, Any]]:
    """``(checkout, sweep root)`` for every OTHER registered worktree's scratch root.

    Only from the main checkout (a linked worktree sweeps its own root and never
    reaches a sibling). A worktree git marks prunable, or with no real
    ``untracked/scratch`` directory (absent or a link), or whose root the sweep
    refuses, is skipped; nothing is created.
    """
    from claude_code_hooks_daemon.core.untracked_roots import resolve_sweep_root

    if not (repo / ".git").is_dir():
        return []
    records, failure = registered_worktrees(repo)
    if failure:
        logger.warning("scratch-sweep: %s", failure)
        return []
    roots: list[tuple[Path, Any]] = []
    for record in records:
        checkout = record.path
        root = checkout / "untracked" / "scratch"
        if record.prunable or checkout.resolve() == repo.resolve():
            continue
        if root.is_symlink() or not root.is_dir():
            continue
        sweep_root = resolve_sweep_root(
            root,
            project_root=checkout,
            config=config.scratch,
            reference_roots=tuple(config.reference_repos.roots),
        )
        if sweep_root.refusal:
            logger.info("scratch-sweep: %s not swept: %s", root, sweep_root.refusal)
            continue
        roots.append((checkout, sweep_root))
    return roots


def delete_refusal(sweep_root: Any) -> str:
    """Why the apply may not delete from ``sweep_root``; "" when it may."""
    if sweep_root.refusal:
        return str(sweep_root.refusal)
    if sweep_root.apply_refusal:
        return str(sweep_root.apply_refusal)
    path = Path(sweep_root.path)
    if path.is_symlink() or not path.is_dir():
        return f"{path} is not a directory"
    return ""


def record_scratch_inventory(sources: ScratchSources, report: Any) -> None:
    """Write the cached inventory from a report this run already made (Plan 00627 Task 5.1).

    Only the project's own scratch root is cached (a ``--root`` run is not), and
    a failure to write is logged, never fatal: the report itself still prints.
    """
    from claude_code_hooks_daemon.core import scratch_inventory

    path = sources.repo / "untracked" / scratch_inventory.INVENTORY_FILE
    try:
        refreshed = scratch_inventory.refresh_inventory(
            path,
            lambda: report,
            now=sources.wall_clock(),
            caps=sources.config.scratch.caps,
            store=lambda: scratch_store_status(sources.store_path, sources.retention_hours()),
        )
    except (OSError, ValueError) as exc:
        log_and_continue(
            logger,
            exc,
            reason="scratch inventory not written; the sweep report itself still prints",
        )
    else:
        logger.debug("scratch inventory written: %d entries", len(refreshed.entries))


def _delete_due_scratch(
    sources: ScratchSources,
    sweep_root: Any,
    report: Any,
    emit: Callable[[str], None],
    own_session: str | None,
    hold_worktree: Path | None = None,
) -> ScratchApplyResult:
    """Delete every due top-level entry and session child of ``report``, permanently.

    ``hold_worktree`` names the linked worktree whose scratch root this is: only then is a due
    top-level UNCERTAIN entry MOVED into the hold store (never deleted) when every refusal of
    :mod:`~claude_code_hooks_daemon.core.scratch_hold` passes (GitHub #1060). None: no hold.

    An entry that holds a ``.scratch-keep`` marker, is in use (read fresh just before its
    deletion), sits in the session directory ``own_session`` owns, or whose session directory
    is kept or in use, is left. ``own_session`` None means the owner is unknown: every
    session directory is then left. Only a DISPOSABLE entry is deleted: an UNCERTAIN one (a
    file no no-value proof covers) or a REFERENCED one (a tracked file names it) may be real
    work, so it is kept and reported in ``skipped`` with its verdict (GitHub #857).
    No archive store is opened and no lock is taken.
    """
    from claude_code_hooks_daemon.core.scratch_archive_facts import entry_in_use
    from claude_code_hooks_daemon.core.scratch_deletion import (
        EVENTS_FILE_NAME,
        run_scratch_deletion,
    )
    from claude_code_hooks_daemon.core.scratch_session import is_session_dir_name, is_session_dir_of
    from claude_code_hooks_daemon.core.scratch_verdict import Verdict, keep_marker_present
    from claude_code_hooks_daemon.core.scratch_worktree_release import WorktreeRelease

    sources = sources.with_shared_reading()
    resolved, relative = scratch_relative_root(sources, sweep_root)
    events = (sources.store_checkout or sources.repo) / "untracked" / EVENTS_FILE_NAME
    deletable = {Verdict.DISPOSABLE}
    # Due but not proven to hold no value: kept, and said why (GitHub #857).
    held_verdicts = {Verdict.UNCERTAIN, Verdict.REFERENCED}

    def live_in(root: Path, relative_root: str, part: Any) -> Callable[[str], bool]:
        lifetime_only = {row.name for row in part.rows if row.lifetime_only}

        def entry_live(name: str) -> bool:
            sources.discard_shared_reading()
            return entry_in_use(
                name,
                root=root,
                relative_root=relative_root,
                reading=sources.cwds(),
                background=sources.background(),
                lifetime_only=name in lifetime_only,
            )

        return entry_live

    def due(part: Any) -> list[str]:
        return [
            row.name
            for row in part.rows
            if row.due and row.verdict in deletable and not is_session_dir_name(row.name)
        ]

    def held(part: Any) -> list[tuple[str, str, Verdict]]:
        return [
            (row.name, _held_reason(row.verdict.value, row.reasons), row.verdict)
            for row in part.rows
            if row.due and row.verdict in held_verdicts and not is_session_dir_name(row.name)
        ]

    held_store = _hold_store(sources) if hold_worktree is not None else None
    hold_ttl = None if sweep_root.ttl_hours is None else float(sweep_root.ttl_hours)
    held_names: list[str] = []
    held_sizes: list[int] = []

    def hold_one(root: Path, relative_root: str, part: Any, name: str) -> str:
        """Move one UNCERTAIN entry into the hold store; "" when held, else why it was kept."""
        from claude_code_hooks_daemon.core.scratch_hold import (
            PROC_ROOT,
            hold_linked_entry,
            plain_entry_refusal,
        )
        from claude_code_hooks_daemon.core.scratch_hold_store import HoldRefused

        if held_store is None or hold_worktree is None:
            raise RuntimeError("hold_one is only used for a linked worktree's scratch root")
        records = sources.background()
        if records.error:
            return f"not held: the background records could not be read ({records.error})"
        if keep_marker_present(root / name, resolved):
            return "not held: it holds a keep marker"
        if live_in(root, relative_root, part)(name):
            return "not held: it is in use"
        plain = plain_entry_refusal(root, name, sources.wall_clock())
        if plain:
            return f"not held: {plain}"
        budget = sources.config.scratch.hold_pass_max_bytes
        moved = sum(sources.hold_moved)
        if moved >= budget:
            return (
                f"not held: the per-pass byte budget is spent ({moved} of {budget} bytes, "
                "scratch.hold_pass_max_bytes); a later pass tries again"
            )
        try:
            record = hold_linked_entry(
                held_store,
                main_checkout=sources.store_checkout or sources.repo,
                worktree=hold_worktree,
                name=name,
                now=sources.wall_clock(),
                ttl_hours=hold_ttl,
                proc_root=sources.hold_proc_root or PROC_ROOT,
                background_texts=(*records.commands, *records.finished),
                budget_bytes=budget - moved,
            )
        except HoldRefused as exc:
            return f"not held: {exc}"
        except OSError as exc:
            log_and_continue(logger, exc, reason=f"{name}: the hold failed; the pass goes on")
            return f"not held: the hold failed ({exc})"
        held_names.append(name)
        held_sizes.append(record.bytes)
        sources.hold_moved.append(record.bytes)
        emit(f"{APPLY_LABEL}: {name} HELD as {record.hold_id} ({record.bytes} bytes), not deleted")
        return ""

    def holders(part: Any) -> dict[str, tuple[str, ...]]:
        return {row.name: row.releasable_worktrees for row in part.rows if row.releasable_worktrees}

    # A detached worktree deleted with its entry has its git record pruned after (N880, #651).
    release = WorktreeRelease(sources.repo)
    removed: list[str] = []
    skipped: list[tuple[str, str]] = []
    errors: list[str] = []
    freed = 0
    passes: list[tuple[Path, str, str, Any, list[str], dict[str, tuple[str, ...]]]] = [
        (resolved, relative, "", report, due(report), holders(report))
    ]
    for sub in report.sessions:
        name = Path(sub.root).name
        if (
            own_session is None
            or keep_marker_present(Path(sub.root), resolved)
            or (own_session and is_session_dir_of(name, own_session))
            or sources.container_live(resolved, relative, name)
        ):
            continue
        passes.append(
            (resolved / name, f"{relative}/{name}", f"{name}/", sub, due(sub), holders(sub))
        )
    for root, relative_root, prefix, part, names, worktrees in passes:
        for name, why, verdict in held(part):
            if hold_worktree is not None and not prefix and verdict is Verdict.UNCERTAIN:
                not_held = hold_one(root, relative_root, part, name)
                if not not_held:
                    continue
                why = f"{why}; {not_held}"
            skipped.append((f"{prefix}{name}", why))
            emit(f"{APPLY_LABEL}: {prefix}{name} NOT deleted: {why}")
        summary = run_scratch_deletion(
            root,
            names,
            in_use=live_in(root, relative_root, part),
            now=sources.wall_clock(),
            events_path=events,
            emit=emit,
            worktrees=worktrees,
            release=release,
        )
        removed.extend(f"{prefix}{name}" for name in summary.names)
        skipped.extend((f"{prefix}{name}", why) for name, why in summary.skipped)
        errors.extend(f"{prefix}{each}" for each in summary.errors)
        freed += summary.freed_bytes
    return ScratchApplyResult(
        removed=tuple(removed),
        deleted=len(removed),
        freed_bytes=freed,
        skipped=tuple(skipped),
        errors=tuple(errors),
        held=tuple(held_names),
        held_bytes=sum(held_sizes),
    )


def _hold_store(sources: ScratchSources) -> Any:
    """The project's hold store, in the main checkout, bounded by the configured limits."""
    from claude_code_hooks_daemon.core.scratch_deletion import EVENTS_FILE_NAME
    from claude_code_hooks_daemon.core.scratch_hold_store import (
        HoldStore,
        hold_limits_of,
        hold_store_path,
    )

    main = sources.store_checkout or sources.repo
    return HoldStore(
        hold_store_path(main),
        hold_limits_of(sources.config.scratch),
        events_path=main / "untracked" / EVENTS_FILE_NAME,
    )


def _held_reason(verdict: str, reasons: tuple[str, ...]) -> str:
    """Why a due entry was kept: its verdict and the sweep's first reason (GitHub #857)."""
    first = reasons[0] if reasons else "no reason recorded"
    return f"kept, {verdict} (not proven to hold no value): {first}"


def apply_expired_scratch(
    repo: Path,
    *,
    own_session: str | None = None,
    emit: Callable[[str], None] | None = None,
    progress: Any = None,
    budget_seconds: float = SCRATCH_SWEEP_DEFAULT_SECONDS,
    max_inodes: int = SCRATCH_SWEEP_DEFAULT_MAX_INODES,
    scandir: Callable[[str], Any] = os.scandir,
    wall_clock: Callable[[], float] = time.time,
    budget_clock: Callable[[], float] = time.monotonic,
    process_cwds: Callable[[], Mapping[int, Path]] | None = None,
    git_runner: Callable[..., Any] | None = None,
    include_worktrees: bool = True,
    hold_proc_root: Path | None = None,
    entry_share: float | None = None,
) -> ScratchApplyResult:
    """Delete the project's due scratch entries and say what happened; print nothing.

    Plan 00627 R13, granted by the owner for the ``scratch-sweep-apply`` step alone: it
    acts without confirmation, on the project's own ``untracked/scratch`` only, and only
    on what the sweep finds due. Pressure mode is never used: it would take idle entries
    still inside their TTL, which stays behind ``scratch-sweep --apply``'s human
    confirmation. The config is read as the daemon reads it (``.yaml``, then ``.yml``).

    It fails closed: an unreadable config, a root the sweep refuses, or a classification
    that could not read what every entry depends on removes nothing and returns the
    reason in ``refusal``. An entry whose own walk did not finish only defers itself
    (issue #608).

    Args:
        repo: The project root.
        own_session: The calling session's id; its session directory is never touched. ""
            means no session owns one (every session directory is judged); None means the
            owner is unknown, so every session directory is left (fail safe). Never read
            from the environment here: the caller names it.
        emit: Receives one line per entry deleted or refused; None drops them.
        progress: A ``SweepProgress`` for the walk's progress lines; None is silent.
        budget_seconds: The classification walk's time budget (the CLI's by default).
        max_inodes: The classification walk's inode budget (the CLI's by default).
        scandir: The directory lister (tests).
        wall_clock: Wall clock, seconds (tests).
        budget_clock: Monotonic clock for the walk budget (tests).
        process_cwds: Replaces the process-table read (tests).
        git_runner: Replaces the git runner (tests).
        include_worktrees: Also sweep each linked worktree's own ``untracked/scratch`` with
            the same rules and proofs (GitHub #874). Only the main checkout reaches them.
            Events still go to the main checkout's file.
        hold_proc_root: The process table the hold reads for open files and working
            directories (tests); None is ``/proc``.
        entry_share: The fraction of the time budget one entry may spend; None is all of it.
            Only the daemon's automatic pass sets it.

    Returns:
        What was removed, skipped and refused, or the refusal.
    """
    import dataclasses

    from claude_code_hooks_daemon.core.scratch_walk_cursor import CURSOR_FILE_NAME, WalkCursor
    from claude_code_hooks_daemon.core.untracked_roots import resolve_sweep_root
    from claude_code_hooks_daemon.utils.git_repo import GitRepo

    say = emit if emit is not None else _drop
    try:
        config = project_config(repo)
    except (OSError, ValueError) as exc:
        return ScratchApplyResult(refusal=f"the project's config could not be read: {exc}")
    sweep_root = resolve_sweep_root(
        repo / "untracked" / "scratch",
        project_root=repo,
        config=config.scratch,
        reference_roots=tuple(config.reference_repos.roots),
    )
    refusal = delete_refusal(sweep_root)
    if refusal:
        return ScratchApplyResult(refusal=refusal)
    found = GitRepo.resolve_for(repo)
    sources = ScratchSources(
        repo=repo,
        config=config,
        budget_seconds=budget_seconds,
        max_inodes=max_inodes,
        scandir=scandir,
        wall_clock=wall_clock,
        budget_clock=budget_clock,
        process_cwds=process_cwds,
        git_runner=git_runner,
        store_checkout=found.main_worktree_root() if found is not None else repo,
        progress=progress,
        walk_cursor=WalkCursor(get_untracked_dir(repo) / CURSOR_FILE_NAME),
        hold_proc_root=hold_proc_root,
        entry_share=entry_share,
    )
    main = _apply_one_root(sources, sweep_root, say, own_session, main_root=True)
    if main.refusal or not include_worktrees:
        return main
    # Each linked worktree is judged on its own: one whose classification is incomplete adds
    # an error and never spoils the main root's result. Events and the archive store stay in
    # the main checkout (``store_checkout``).
    parts: list[tuple[str, ScratchApplyResult]] = [(".", main)]
    errors = list(main.errors)
    for checkout, wt_root in linked_worktree_scratch_roots(repo, config):
        label = checkout.name
        wt_sources = dataclasses.replace(
            sources,
            repo=checkout,
            shared_reading=None,
            walk_cursor=WalkCursor(get_untracked_dir(checkout) / CURSOR_FILE_NAME),
            extra_background=(sources.background_file,),
        )
        part = _apply_one_root(wt_sources, wt_root, say, own_session, main_root=False)
        if part.refusal:
            errors.append(f"{label}: {part.refusal}")
            continue
        parts.append((label, part))
    return ScratchApplyResult(
        removed=tuple(
            name if label == "." else f"{label}:{name}"
            for label, part in parts
            for name in part.removed
        ),
        deleted=sum(part.deleted for _label, part in parts),
        freed_bytes=sum(part.freed_bytes for _label, part in parts),
        skipped=tuple(
            (name if label == "." else f"{label}:{name}", why)
            for label, part in parts
            for name, why in part.skipped
        ),
        errors=tuple(errors)
        + tuple(f"{label}:{each}" for label, part in parts if label != "." for each in part.errors),
        empty_sessions=tuple(
            name if label == "." else f"{label}:{name}"
            for label, part in parts
            for name in part.empty_sessions
        ),
        roots=tuple((label, part.deleted) for label, part in parts),
        held=tuple(
            name if label == "." else f"{label}:{name}"
            for label, part in parts
            for name in part.held
        ),
        held_bytes=sum(part.held_bytes for _label, part in parts),
        stuck=tuple(
            (name if label == "." else f"{label}:{name}", why)
            for label, part in parts
            for name, why in part.stuck
        ),
    )


def _apply_one_root(
    sources: ScratchSources,
    sweep_root: Any,
    say: Callable[[str], None],
    own_session: str | None,
    *,
    main_root: bool,
) -> ScratchApplyResult:
    """Classify and sweep ONE root; a refusal (incomplete classification) removes nothing."""
    from claude_code_hooks_daemon.core import scratch_sweep
    from claude_code_hooks_daemon.core.scratch_deletion import remove_empty_sessions
    from claude_code_hooks_daemon.core.scratch_verdict import Verdict

    fresh = sources.classify(sweep_root)
    blocking = scratch_sweep.blocking_reasons(fresh)
    if blocking:
        return ScratchApplyResult(
            refusal="the classification is incomplete: " + "; ".join(blocking)
        )
    # Due entries only, never the in-TTL ones. Scratch is deleted outright (Plan 00657).
    result = _delete_due_scratch(
        sources, sweep_root, fresh, say, own_session, None if main_root else sources.repo
    )
    # Only this pass moves the walk cursor, so a walk the deadline cut short resumes (issue #617).
    if sources.walk_cursor is not None:
        sources.walk_cursor.record(str(sweep_root.path), fresh.resume_from)
    ttl_hours = sweep_root.ttl_hours
    # A root that is never cleared has no TTL to age an empty session against, and an unknown
    # owner means no session directory is touched at all.
    empty = (
        ()
        if ttl_hours is None or own_session is None
        else tuple(
            remove_empty_sessions(Path(sweep_root.path), ttl_hours, time.time(), own_session)
        )
    )
    # The report this run already made: a second classification would walk the tree again.
    # Only the main checkout caches an inventory (it is the project's own, not a worktree's).
    if main_root:
        record_scratch_inventory(sources, fresh)
    return ScratchApplyResult(
        removed=result.removed,
        deleted=result.deleted,
        freed_bytes=result.freed_bytes,
        skipped=result.skipped,
        errors=result.errors,
        empty_sessions=empty,
        held=result.held,
        held_bytes=result.held_bytes,
        stuck=tuple(
            (row.name, "; ".join(row.reasons))
            for row in fresh.rows
            if row.verdict is Verdict.STUCK and not row.walk_complete
        ),
    )


def _drop(_line: str) -> None:
    """The ``emit`` of a caller that wants no lines."""
