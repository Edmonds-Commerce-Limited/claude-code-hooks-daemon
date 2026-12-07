"""Evacuate a linked worktree's scratch so ``worktree-reap --reap`` can remove it (Plan 00627 Task 6.2).

The only caller is ``cmd_worktree_reap``, and only when every path a removal
would lose is under ``untracked/scratch/``. The gate
(:mod:`core.worktree_scratch_evacuation`) refuses every hold before anything is
packed. A session directory's children are archived like root entries, after
the same-named session directory is made in the main checkout (so each restores
there), and the emptied session directory is then removed (Plan 00646 Task 2.3, 2.7).

Order, per worktree: preconditions, GNU tar, one fresh classification and the
all-or-nothing gate, then machine consent (the caller has proven the branch
started and merged: :func:`worktree_judging.unstarted_refusal`). Only after consent
is the main checkout's store opened (opening creates it, so no refusal path
reaches it), and one ``apply_sweep`` runs with expiry off, bound to the consent
decided before packing. Every entry must come back ``archived``;
otherwise the worktree is kept and each archive made is named with its
restore command. Time passes before packing, so every keep predicate
(live processes, work-queue holds, git locks, reapability) is read again after
consent, before packing, and again with the blockers before removal: only a
worktree nothing keeps reaches ``git worktree remove``.

The consent is the merged proof, not a typed phrase (Plan 00646 Q1); the
``scratch-sweep --apply`` confirmation is a separate route and is unchanged.
"""

from __future__ import annotations

import dataclasses
import logging
import math
import os
import shlex
import stat
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Protocol

from claude_code_hooks_daemon.core.scratch_archive_apply import LOOSE_ROOT
from claude_code_hooks_daemon.core.scratch_archive_facts import container_in_use, liveness_unknown
from claude_code_hooks_daemon.core.scratch_verdict import Judgement
from claude_code_hooks_daemon.core.scratch_walk import EntryStats
from claude_code_hooks_daemon.core.worktree_scratch_evacuation import (
    EvacuationGate,
    evacuation_gate,
    session_names,
)
from claude_code_hooks_daemon.core.worktree_side import (
    classify_listing,
    other_side_note,
    read_common_git_dir,
)
from claude_code_hooks_daemon.utils.bounded_walk import Bounded
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import GitRepo, parse_worktree_porcelain, run_git
from claude_code_hooks_daemon.utils.path_containment import path_relative_to


class EvacuationTarget(Protocol):
    """The worktree being evacuated: ``WorktreeState`` from the reap, or the sweep's own."""

    @property
    def name(self) -> str: ...

    @property
    def path(self) -> Path: ...


_LOG = logging.getLogger(__name__)

SCRATCH_PREFIX: Final[str] = "untracked/scratch/"
_SCRATCH_RELATIVE: Final[str] = "untracked/scratch"
_KEEP: Final[str] = "KEEP   "
_OFFER: Final[str] = "OFFER   "
#: The most seconds one loose directory's size walk may take.
_LOOSE_WALK_SECONDS: Final[float] = 60.0
#: A leftover claim is done when removed after its archive, or renamed back
#: (then judged again, and required to be archived, as an entry).
_RESUME_DONE: Final[frozenset[str]] = frozenset({"removed", "renamed-back"})

Confirm = Callable[[str, EvacuationGate], bool]


@dataclass(frozen=True)
class EvacuateSeams:
    """Test seams; the defaults are the real clock, processes and git."""

    #: A test seam only: no production caller sets it (the sweep pins
    #: :func:`machine_consent`); tests use it to observe or withhold consent.
    confirm: Confirm | None = None
    wall_clock: Callable[[], float] = time.time
    #: Must be non-empty when given: an empty map reads as "liveness unknown".
    process_cwds: Callable[[], Mapping[int, Path]] | None = None
    git_runner: Callable[..., Any] | None = None
    tar_path: str | None = None
    #: ``apply_sweep``'s crash seam: called after each claim, pack and record append.
    after_step: Callable[[str, str], None] | None = None


@dataclass(frozen=True)
class Evacuation:
    """``evacuated`` only when every entry was archived; ``lines`` are printed as given."""

    evacuated: bool
    lines: tuple[str, ...]
    #: True only for the dry run's answer: the gate let every entry through and ``--reap``
    #: would archive them. Nothing was packed. The preview reads this, never the line text.
    offered: bool = False


def only_scratch(blockers: Sequence[str]) -> bool:
    """True when there are blockers and every one is the scratch root or under it."""
    return bool(blockers) and all(
        blocker == SCRATCH_PREFIX or blocker.startswith(SCRATCH_PREFIX) for blocker in blockers
    )


def machine_consent(_relative: str, _gate: EvacuationGate) -> bool:
    """The consent given for a branch already proven merged (Plan 00646 Q1).

    Callers reach the archive only after proving the worktree loses nothing but
    ``untracked/scratch/``: merged, no uncommitted path, no live process.
    """
    return True


def evacuate_scratch(
    main: Path,
    state: EvacuationTarget,
    *,
    reap: bool,
    seams: EvacuateSeams | None = None,
    recheck: Callable[[], str | None] | None = None,
) -> Evacuation:
    """Evacuate ``state``'s scratch root into ``main``'s store, or say why not.

    The caller has proven the worktree merged and otherwise clean, so consent is
    :func:`machine_consent` unless a test seam answers instead.
    ``recheck`` runs after consent and before anything is packed: time passes
    before packing, so the caller's keep predicates are read again, and any reason it returns keeps the scratch untouched.
    """
    seams = seams or EvacuateSeams()
    name = state.name
    refusal, relative = _precondition_refusal(main, state.path, seams)
    if refusal:
        return _keep(name, refusal)
    from claude_code_hooks_daemon.config.models import Config

    config = Config.load_or_default(main / ".claude" / "hooks-daemon.yaml")
    loose = _loose_names(state.path, config)
    problem = _scratch_root_problem(state.path)
    if problem and not (loose and not os.path.lexists(state.path / "untracked" / "scratch")):
        return _keep(name, problem)
    scratch = (
        Evacuation(False, (), offered=True)
        if problem
        else _evacuate_root(main, state, config, relative, reap, seams, recheck)
    )
    if not loose or not (scratch.evacuated or scratch.offered):
        return scratch
    if not reap:
        offer = (
            f"{_OFFER}{name}: --reap archives {len(loose)} loose ignored file(s) of untracked/ "
            f"into the main checkout's store: {', '.join(f'{LOOSE_ROOT}/{each}' for each in loose)}"
        )
        return dataclasses.replace(scratch, lines=(*scratch.lines, offer))
    archived = _archive_loose(main, state, config, loose, seams, recheck)
    return Evacuation(
        archived.evacuated and (scratch.evacuated or bool(problem)),
        (*scratch.lines, *archived.lines),
    )


def _keep(name: str, *reasons: str) -> Evacuation:
    """A refusal: the worktree is kept and nothing was changed by this call."""
    return Evacuation(False, tuple(f"{_KEEP} {name}: evacuation refused: {r}" for r in reasons))


def _loose_names(worktree: Path, config: Any) -> tuple[str, ...]:
    """The files and directories directly in ``untracked/`` a removal would lose (N851), by name."""
    from claude_code_hooks_daemon.core.branch_cleanup import loose_untracked_blockers

    prefix = "untracked/"
    return tuple(
        entry.removeprefix(prefix).removesuffix("/")
        for entry in loose_untracked_blockers(
            worktree, config.branches.cleanup_after_merge.regenerable
        )
    )


def _evacuate_root(
    main: Path,
    state: EvacuationTarget,
    config: Any,
    relative: str,
    reap: bool,
    seams: EvacuateSeams,
    recheck: Callable[[], str | None] | None,
) -> Evacuation:
    """Evacuate ``state``'s ``untracked/scratch`` once the preconditions hold."""
    from claude_code_hooks_daemon.core.untracked_roots import resolve_sweep_root

    name = state.name

    def keep(*reasons: str) -> Evacuation:
        return _keep(name, *reasons)

    worktree = state.path
    root = worktree / "untracked" / "scratch"
    sweep_root = resolve_sweep_root(
        root,
        project_root=worktree,
        config=config.scratch,
        reference_roots=tuple(config.reference_repos.roots),
    )
    if sweep_root.refusal or sweep_root.apply_refusal:
        return keep(str(sweep_root.refusal or sweep_root.apply_refusal))
    if sweep_root.ttl_hours is None:
        return keep(f"{root} is never cleared by TTL; a human moves it")
    tar = None
    if reap:
        from claude_code_hooks_daemon.core.scratch_archive_pack import PackRefused, find_gnu_tar

        try:
            tar = find_gnu_tar(seams.tar_path)
        except PackRefused as exc:
            return keep(str(exc))
    sources = _sources(main, worktree, config, seams)
    report = sources.classify(sweep_root)
    held = _live_holds(sources, Path(sweep_root.path).resolve(), report)
    if held:
        return keep(*held)
    gate = evacuation_gate(
        report,
        ttl_hours=float(sweep_root.ttl_hours),
        max_inodes=sources.max_inodes,
        quiet_minutes=config.branches.evacuation_quiet_minutes,
    )
    if gate.blockers:
        return keep(*gate.blockers)
    names = ", ".join(row.name for row in report.rows)
    released = _released_notes(report, name, archived=reap and tar is not None)
    if not reap or tar is None:
        return Evacuation(
            False,
            (
                *released,
                f"{_OFFER}{name}: --reap archives {gate.entries} scratch entries "
                f"({gate.not_due} not yet due) into the main checkout's store: {names}",
            ),
            offered=True,
        )
    if not (seams.confirm or machine_consent)(relative, gate):
        return keep("consent was withheld; nothing was changed")
    changed = recheck() if recheck is not None else None
    if changed:
        return keep(f"before packing: {changed}; nothing was changed")
    packed = _pack(sources, sweep_root, gate, tar, name, seams.after_step)
    return dataclasses.replace(packed, lines=(*released, *packed.lines))


def _archive_loose(
    main: Path,
    state: EvacuationTarget,
    config: Any,
    names: Sequence[str],
    seams: EvacuateSeams,
    recheck: Callable[[], str | None] | None,
) -> Evacuation:
    """Archive the files and directories ``names`` of the worktree's ``untracked/`` into the main store (N851).

    The caller has proven the branch merged and that these entries are all a removal
    would still lose. They go through the same claim, pack, verify, record and
    remove steps as scratch entries (``apply_sweep``), each with a restore line.
    An entry something names (a live process, a background command) or a tracked
    file cites is left in place, and the worktree is kept. So is a directory
    over the archive's inode cap (``scratch.archive`` walks no more than
    ``max_inodes``): the refusal names its size.
    """
    from claude_code_hooks_daemon.core.scratch_archive import (
        ArchiveStore,
        StoreBusy,
        StoreRefused,
    )
    from claude_code_hooks_daemon.core.scratch_archive_apply import (
        ApplyFacts,
        ApplySettings,
        Pressure,
        apply_sweep,
    )
    from claude_code_hooks_daemon.core.scratch_archive_facts import LazyReferences
    from claude_code_hooks_daemon.core.scratch_archive_pack import PackRefused, find_gnu_tar
    from claude_code_hooks_daemon.core.scratch_references import build_references

    name = state.name
    worktree = state.path
    try:
        tar = find_gnu_tar(seams.tar_path)
    except PackRefused as exc:
        return _keep(name, str(exc))
    changed = recheck() if recheck is not None else None
    if changed:
        return _keep(name, f"before packing: {changed}; nothing was changed")
    sources = _sources(main, worktree, config, seams)
    root = worktree / "untracked"
    walked = _walk_directories(root, names, sources.max_inodes, sources.now().timestamp())
    oversize = {
        each: _oversize_reason(found) for each, found in walked.items() if not found.complete
    }
    judged = _judge_directories(root, walked, sources.project_git)
    held = {each: why for each, why in _held_reasons(judged).items() if each not in oversize}
    packable = tuple(each for each in names if each not in oversize and each not in held)
    pinned_late: dict[str, str] = {}
    referenced = LazyReferences(lambda: build_references(sources.project_git(), LOOSE_ROOT))

    def classify() -> Any:
        # Runs under the store lock, just before the pack: a keep marker dropped since
        # the judgement is read afresh, as ``_session_kept`` does for a session.
        pinned_late.update(
            _pinned_since_judged(root, tuple(each for each in packable if each in judged))
        )
        return _loose_report(
            root,
            tuple(each for each in packable if each not in pinned_late),
            walked,
            judged,
            referenced,
        )

    facts = ApplyFacts(
        classify=classify,
        entry_live=_live_in(sources, root.resolve(), LOOSE_ROOT),
        referenced=referenced,
    )
    settings = ApplySettings(
        root=root,
        original_prefix=LOOSE_ROOT,
        checkout=str(worktree.resolve()),
        tar=tar,
        max_inodes=sources.max_inodes,
        retention_hours=sources.retention_hours(),
        clock=sources.now,
        empty_session_hours=None,
        # The prefix is the main checkout's too, so this pass would judge its archives by
        # the worktree's claims; ``scratch-sweep --apply`` from the main checkout expires them.
        expire=False,
        # An evacuation, as the scratch pass is: a cited (REFERENCED) entry is archived
        # never-expiring rather than refused at the claim's reference re-check.
        pressure=Pressure(idle_hours=0.0, ttl_hours=0.0, evacuating=True),
    )
    try:
        with ArchiveStore.open(sources.store_path) as store, store.lock():
            result = apply_sweep(store, facts, settings, after_step=seams.after_step or _no_step)
    except (StoreRefused, StoreBusy, OSError) as exc:
        _LOG.warning("evacuation of %s loose entries refused: %s", name, exc)
        return _keep(name, str(exc))
    archived, unfinished, _acted = _read_result(f"{LOOSE_ROOT}/", result, frozenset())
    done = {entry for entry, _ in archived}
    unfinished.extend(f"{LOOSE_ROOT}/{each}: {reason}" for each, reason in oversize.items())
    unfinished.extend(f"{LOOSE_ROOT}/{each}: {reason}" for each, reason in held.items())
    unfinished.extend(f"{LOOSE_ROOT}/{each}: {reason}" for each, reason in pinned_late.items())
    unfinished.extend(
        f"{LOOSE_ROOT}/{each}: not archived (it is no longer a plain file or a directory)"
        for each in packable
        if os.path.lexists(root / each)
        and f"{LOOSE_ROOT}/{each}" not in done
        and not any(line.startswith(f"{LOOSE_ROOT}/{each}:") for line in unfinished)
    )
    restore = daemon_cli_command_for_docs("scratch-sweep", "--root", LOOSE_ROOT, "restore")
    lines = [
        f"ARCHIVED {name}: {entry} archive {archive_id}; restore it from the "
        f"main checkout with `{restore} {shlex.quote(archive_id)}`"
        for entry, archive_id in archived
    ]
    lines.extend(f"{_KEEP} {name}: evacuation refused: {reason}" for reason in unfinished)
    return Evacuation(not unfinished, tuple(lines))


def _walk_directories(
    root: Path, names: Sequence[str], max_inodes: int, now: float
) -> Mapping[str, Bounded[EntryStats]]:
    """The bounded walk of each of ``names`` that is a real directory of ``root`` (never a link)."""
    from claude_code_hooks_daemon.core.scratch_walk import WalkBudget, walk_entry

    found: dict[str, Bounded[EntryStats]] = {}
    for each in names:
        try:
            info = os.lstat(root / each)
        except FileNotFoundError as exc:
            log_and_continue(
                _LOG,
                exc,
                reason=f"{each} is gone: there is nothing left to walk",
                level=logging.DEBUG,
            )
            continue
        if stat.S_ISDIR(info.st_mode):
            budget = WalkBudget(seconds=_LOOSE_WALK_SECONDS, max_inodes=max_inodes)
            found[each] = walk_entry(root, each, now=now, budget=budget)
    return found


def _oversize_reason(walked: Bounded[EntryStats]) -> str:
    """Why a directory the walk could not finish is refused: the cap or deadline it hit."""
    return f"too large to archive ({walked.reason}): move it aside or archive it by hand"


def _judge_directories(
    root: Path,
    walked: Mapping[str, Bounded[EntryStats]],
    read_project: Callable[[], Any],
) -> Mapping[str, Judgement]:
    """Each walked directory judged by the scratch ladder (``judge``), as due, idle and unreferenced.

    Tracked files and references are read by the caller's keep predicates, so they
    are given as none here. A keep marker (KEPT) comes out of the same rule a scratch
    entry is held by. A directory holding a ``.git`` marker has its repositories
    classified by the scratch pass's own ``classify_entry`` against the project's git,
    which ``read_project`` reads once and only when such a directory exists (None when
    it could not be read, which keeps the entry STUCK): an unpushed or foreign
    repository is held, a clean related one is archived. A hard link holds nothing:
    the archive stores it by content.
    """
    from claude_code_hooks_daemon.core.scratch_clock import EntryAge
    from claude_code_hooks_daemon.core.scratch_references import References
    from claude_code_hooks_daemon.core.scratch_repos import RepoKind, classify_entry
    from claude_code_hooks_daemon.core.scratch_verdict import judge

    due = EntryAge(age_seconds=0.0, due=True, lifetime_exceeded=None)
    judged: dict[str, Judgement] = {}
    project: Any = None
    project_read = False
    for each, walk in walked.items():
        if not walk.complete:
            continue
        stats = walk.value
        repos = None
        if stats.git_markers and not project_read:
            project, project_read = read_project(), True
        if stats.git_markers and project is not None:
            repos = classify_entry(
                root,
                each,
                nodes=tuple(node.path for node in stats.nodes),
                markers=stats.git_markers,
                project=project,
            )
            standalone = sorted(
                marker for marker, kind in repos.kinds.items() if kind is RepoKind.STANDALONE
            )
            if standalone:
                # A repository with no tie to the project may hold work nothing else
                # holds, and the scratch pass's own P7 ruling is not extended to a
                # worktree's loose directories: it is held, as it was.
                repos = dataclasses.replace(
                    repos,
                    stuck=(
                        *repos.stuck,
                        f"{standalone[0]} is a repository unrelated to the project; "
                        "move it aside or archive it by hand",
                    ),
                )
        judged[each] = judge(
            walk, age=due, liveness=(), references=References(sites=()), repos=repos
        )
    return judged


def _held_reasons(judged: Mapping[str, Judgement]) -> Mapping[str, str]:
    """The reason each directory is held, for every one ``judge`` would not archive."""
    from claude_code_hooks_daemon.core.scratch_verdict import Verdict

    archivable = {Verdict.UNCERTAIN, Verdict.DISPOSABLE}
    return {
        each: f"held, {judgement.verdict.name}: {'; '.join(judgement.reasons)}"
        for each, judgement in judged.items()
        if judgement.verdict not in archivable
    }


def _pinned_since_judged(root: Path, names: Sequence[str]) -> Mapping[str, str]:
    """The directories of ``names`` that hold a keep marker now, each with its held reason.

    ``names`` are directories only: a plain file has no marker to read.
    """
    from claude_code_hooks_daemon.core.scratch_verdict import KEEP_MARKER, keep_marker_present

    return {
        each: f"held, KEPT: pinned by {KEEP_MARKER} (added since it was judged)"
        for each in names
        if keep_marker_present(root / each)
    }


def _loose_report(
    root: Path,
    names: Sequence[str],
    walked: Mapping[str, Bounded[EntryStats]],
    judged: Mapping[str, Judgement],
    referenced: Callable[[str], bool],
) -> Any:
    """A fresh report of the loose entries still plain files or directories, each due and actionable.

    The consent is the merged proof the caller holds, so an entry is judged UNCERTAIN
    and due: archived under the ``scratch.archive`` UNCERTAIN retention, which the
    scratch sweep's expiry (``scratch-sweep --apply``) honours, never kept for ever.
    An entry a tracked file cites (or whose references are unknown, as ``referenced``
    answers) is REFERENCED: archived never-expiring, as the scratch path does (N860).
    A link or special file is not listed; ``walked`` holds each directory's walk and
    ``judged`` its verdict, which only an archivable one reaches here.
    """
    from claude_code_hooks_daemon.core.scratch_sweep import EntryRow, SweepReport
    from claude_code_hooks_daemon.core.scratch_verdict import RepositoryMarker, Verdict
    from claude_code_hooks_daemon.core.scratch_walk import NodeKind

    rows: list[EntryRow] = []
    for each in names:
        try:
            info = os.lstat(root / each)
        except FileNotFoundError as exc:
            log_and_continue(
                _LOG,
                exc,
                reason=f"{each} is gone: there is nothing left to archive",
                level=logging.DEBUG,
            )
            continue
        is_dir = stat.S_ISDIR(info.st_mode)
        if not (is_dir or stat.S_ISREG(info.st_mode)):
            continue
        counted = walked.get(each)
        judgement = judged.get(each)
        rows.append(
            EntryRow(
                name=each,
                kind=NodeKind.DIRECTORY if is_dir else NodeKind.FILE,
                verdict=Verdict.REFERENCED if referenced(each) else Verdict.UNCERTAIN,
                reasons=("an ignored entry of a merged worktree's untracked/",),
                proofs=(),
                repository=judgement.repository if judgement else RepositoryMarker.NONE,
                git_markers=judgement.git_markers if judgement else (),
                walk_complete=True,
                directories=counted.value.directories if counted else 0,
                files=counted.value.files if counted else 1,
                bytes=counted.value.bytes if counted else info.st_size,
                age_hours=0.0,
                due=True,
                uncovered=(),
                uncovered_count=0,
            )
        )
    return SweepReport(str(root), tuple(rows), True, (), ())


#: Why liveness that cannot be read refuses before the gate releases STUCK and session holds.
LIVENESS_UNKNOWN_BLOCKER: Final[str] = (
    "liveness unknown ({detail}): a STUCK or session-held entry is only released while "
    "every process and background record can be read"
)
#: A session directory a live process or a running background command uses.
SESSION_IN_USE_BLOCKER: Final[str] = (
    "{name}: a live process or a running background command uses the session directory"
)


def _live_holds(sources: Any, resolved: Path, report: Any) -> list[str]:
    """What is in use now and must refuse, read before the gate releases any hold (N846).

    The gate lets a STUCK entry, and one LIVE only through its session directory's
    hold, be archived: those lose nothing restorable. That is safe only while the
    live signals are known, so an unreadable process table or background record
    refuses here, and every session directory is judged again on LIVE signals alone
    (a working directory at it, a running command or process naming it), never on
    a finished command's record. One reading serves every session directory.
    """
    reading, background = _live_reading(sources)
    unknown = liveness_unknown(reading, background)
    if unknown:
        return [LIVENESS_UNKNOWN_BLOCKER.format(detail=unknown)]
    return [
        SESSION_IN_USE_BLOCKER.format(name=session)
        for session in sorted(session_names(report))
        if _session_in_use(resolved, session, reading, background)
    ]


def _live_reading(sources: Any) -> tuple[Any, Any]:
    """A fresh process table and the RUNNING background commands: finished ones dropped."""
    return sources.cwds(), dataclasses.replace(sources.background(), finished=())


def _session_in_use(resolved: Path, session: str, reading: Any, background: Any) -> bool:
    """Session directory ``session`` held by a live signal in ``reading`` and ``background``."""
    return container_in_use(
        session,
        root=resolved,
        relative_root=_SCRATCH_RELATIVE,
        reading=reading,
        background=background,
    )


def _released_notes(report: Any, name: str, *, archived: bool) -> tuple[str, ...]:
    """One line per entry whose finished background command was released (N838).

    Read from the rows of the classification the gate judged (``released_by_finished``),
    so the note and the verdict come from one read of the records. ``archived`` is False
    for the dry run, which words it as what ``--reap`` will do: nothing is packed then.
    """
    outcome = "archived restorable" if archived else "will be archived restorable"
    split = session_names(report)
    notes: list[str] = []
    for part in (report, *report.sessions):
        for row in part.rows:
            if (part is report and row.name in split) or not row.released_by_finished:
                continue
            notes.append(
                f"RELEASED {name}: {row.name}: a background command names it, but no running "
                f"process is recorded for it, and it was quiet past the release window; {outcome}"
            )
    return tuple(notes)


@dataclass(frozen=True)
class _SweepTarget:
    """A worktree ``branch-sweep --clean`` evacuates: its directory name and path."""

    name: str
    path: Path


def sweep_evacuator(
    main: Path,
    *,
    seams: EvacuateSeams | None = None,
    process_cwds: Callable[[], Mapping[int, Path]] | None = None,
) -> Callable[[str, Path, bool], tuple[bool, tuple[str, ...]]]:
    """The evacuator ``branch_cleanup.clean_sweep`` calls for a merged scratch-only worktree.

    Plan 00646 Task 2.3 (N774). The sweep only calls it once the branch is proven
    merged and a removal would lose nothing but ``untracked/scratch/``, so the
    consent is that proof; everything else is
    :func:`evacuate_scratch` unchanged: the all-or-nothing gate, the archive into
    the main checkout's store and a restore line per entry. A process whose
    working directory is inside the worktree refuses it, before the archive and
    again before packing. ``process_cwds`` is that probe's seam (pid -> cwd); an
    empty read (no ``/proc``, nothing readable) is liveness unknown and refuses.
    With ``dry_run`` the gate is asked and nothing is packed: True means it
    would let every entry through.
    """
    from claude_code_hooks_daemon.core.worktree_reaping import (
        default_process_cwds,
        live_pids_under,
    )

    read_cwds = process_cwds or default_process_cwds
    machine = dataclasses.replace(seams or EvacuateSeams(), confirm=machine_consent)

    def live(worktree: Path) -> str | None:
        cwds = read_cwds()
        if not cwds:
            # The probe never sees its own process, so an empty read is a failed one.
            return "liveness unknown: no process working directory could be read"
        pids = live_pids_under(worktree, cwds)
        if not pids:
            return None
        listed = ", ".join(str(pid) for pid in pids)
        return f"a live process has its working directory inside it (pids {listed})"

    def evacuate(_branch: str, worktree: Path, dry_run: bool) -> tuple[bool, tuple[str, ...]]:
        reason = live(worktree)
        if reason is not None:
            return False, (f"{_KEEP} {worktree.name}: evacuation refused: {reason}",)
        result = evacuate_scratch(
            main,
            _SweepTarget(worktree.name, worktree),
            reap=not dry_run,
            seams=machine,
            recheck=lambda: live(worktree),
        )
        if dry_run:
            return result.offered, result.lines
        return result.evacuated, result.lines

    return evacuate


def _precondition_refusal(main: Path, worktree: Path, seams: EvacuateSeams) -> tuple[str, str]:
    """``(refusal, worktree path relative to main)``; the refusal is "" when every check holds."""
    found = GitRepo.resolve_for(main)
    if (
        not (main / ".git").is_dir()
        or found is None
        or found.main_worktree_root().resolve() != main.resolve()
    ):
        return f"{main} is not the main checkout; evacuation runs from there only", ""
    runner = seams.git_runner or run_git
    listing = runner(main, "worktree", "list", "--porcelain")
    if listing.returncode != 0:
        return f"git worktree list failed: {listing.stderr.strip()}", ""
    common = read_common_git_dir(main, runner)
    if common is None:
        return f"git could not name the common git dir of {main}", ""
    classified = classify_listing(parse_worktree_porcelain(listing.stdout), common)
    for item in classified:
        note = other_side_note(item.side)
        if note is not None and worktree.resolve() in {
            item.record.path.resolve(),
            *([item.local_path.resolve()] if item.local_path is not None else []),
        }:
            # Recorded by the other side, its path looks missing here; the match below
            # would call it unregistered. Name the real reason and touch nothing.
            return f"{worktree}: {note}; evacuation runs only from the side that made it", ""
    records = [
        item.record for item in classified if item.record.path.resolve() == worktree.resolve()
    ]
    if len(records) != 1 or worktree.resolve() == main.resolve():
        return f"{worktree} is not one registered linked worktree of {main}", ""
    if records[0].prunable or records[0].locked:
        return f"{worktree} is prunable or locked", ""
    try:
        relative = path_relative_to(worktree.resolve(), main.resolve()).as_posix()
    except ValueError:
        return f"{worktree} is not inside {main}, so it has no path relative to it", ""
    return "", relative


def _scratch_root_problem(worktree: Path) -> str:
    """Why ``untracked/scratch`` cannot be evacuated ("" when it is a real directory)."""
    root = worktree / "untracked" / "scratch"
    if (worktree / "untracked").is_symlink() or root.is_symlink() or not root.is_dir():
        return f"{root} is not a real directory"
    return ""


def _sources(main: Path, worktree: Path, config: Any, seams: EvacuateSeams) -> Any:
    """The worktree's facts, reading the background records of BOTH checkouts."""
    from claude_code_hooks_daemon.daemon.cli import (
        SCRATCH_SWEEP_DEFAULT_MAX_INODES,
        SCRATCH_SWEEP_DEFAULT_SECONDS,
        _ScratchSources,
    )

    main_sources = _ScratchSources(
        repo=main,
        config=config,
        budget_seconds=SCRATCH_SWEEP_DEFAULT_SECONDS,
        max_inodes=SCRATCH_SWEEP_DEFAULT_MAX_INODES,
        scandir=os.scandir,
        wall_clock=seams.wall_clock,
        budget_clock=time.monotonic,
        process_cwds=seams.process_cwds,
        git_runner=seams.git_runner,
        store_checkout=main,
    )
    return dataclasses.replace(
        main_sources,
        repo=worktree,
        extra_background=(main_sources.background_file,),
        release_finished_after_minutes=float(config.branches.evacuation_quiet_minutes),
        # A young repository is classified here only, so PROTECTED still refuses (N846).
        classify_young_repos=True,
        evacuating=True,
    )


def _pack(
    sources: Any,
    sweep_root: Any,
    gate: EvacuationGate,
    tar: Any,
    name: str,
    after_step: Callable[[str, str], None] | None,
) -> Evacuation:
    """One ``apply_sweep`` plus one per session directory, under the main store's lock.

    Bound to ``gate.consent``; the session pass is the ``scratch-sweep --apply`` one.
    """
    from claude_code_hooks_daemon.core.scratch_archive import (
        ArchiveStore,
        StoreBusy,
        StoreRefused,
    )
    from claude_code_hooks_daemon.core.scratch_archive_apply import (
        ApplyFacts,
        ApplySettings,
        apply_sessions,
        apply_sweep,
        session_facts,
    )
    from claude_code_hooks_daemon.core.scratch_archive_facts import LazyReferences
    from claude_code_hooks_daemon.core.scratch_references import build_references
    from claude_code_hooks_daemon.core.scratch_sweep import SweepReport

    resolved = Path(sweep_root.path).resolve()

    parent_references = LazyReferences(
        lambda: build_references(sources.project_git(), _SCRATCH_RELATIVE)
    )
    facts = ApplyFacts(
        classify=lambda: sources.classify(sweep_root),
        entry_live=_live_in(sources, resolved, _SCRATCH_RELATIVE),
        referenced=parent_references,
    )

    def for_session(session: str) -> Any:
        relative = f"{_SCRATCH_RELATIVE}/{session}"
        return session_facts(
            facts,
            session,
            session_dir=Path(sweep_root.path) / session,
            child_live=_live_in(sources, resolved / session, relative),
            child_referenced=LazyReferences(
                lambda: build_references(sources.project_git(), relative)
            ),
            container_referenced=parent_references.root_named,
            container_live=lambda: _session_in_use(resolved, session, *_live_reading(sources)),
        )

    settings = ApplySettings(
        root=Path(sweep_root.path),
        original_prefix=_SCRATCH_RELATIVE,
        checkout=str(sources.repo.resolve()),
        tar=tar,
        max_inodes=sources.max_inodes,
        retention_hours=sources.retention_hours(),
        clock=sources.now,
        empty_session_hours=None,
        pressure=gate.consent,
        expire=False,
    )
    steps = after_step or _no_step
    approved = frozenset(gate.sessions)
    unapproved: set[str] = set()

    def approved_classify() -> SweepReport:
        """The fresh classification narrowed to the gate's sessions; others are noted, never packed."""
        report = facts.classify()
        unapproved.update(session_names(report) - approved)
        return dataclasses.replace(
            report,
            sessions=tuple(sub for sub in report.sessions if Path(sub.root).name in approved),
        )

    # Before the store is opened: a session the gate never saw has no twin in the
    # main checkout, so nothing is archived for it (all or nothing, like every recheck).
    appeared = session_names(facts.classify()) - approved
    if appeared:
        return Evacuation(
            False,
            (
                f"{_KEEP} {name}: evacuation refused: a session directory appeared after the "
                f"gate: {', '.join(sorted(appeared))}; nothing was changed",
            ),
        )
    try:
        with ArchiveStore.open(sources.store_path) as store, store.lock():
            # Under the store lock, before anything is archived: a restore opens the
            # session directory in the main checkout and never creates it.
            record_names, clashes, mirror_refusal = _mirror_sessions(
                Path(sources.store_checkout) / _SCRATCH_RELATIVE,
                Path(sweep_root.path),
                gate.sessions,
                sources,
                store,
            )
            if mirror_refusal:
                return Evacuation(False, (f"{_KEEP} {name}: evacuation refused: {mirror_refusal}",))
            result = apply_sweep(store, facts, settings, after_step=steps)
            sessions = apply_sessions(
                store,
                dataclasses.replace(facts, classify=approved_classify),
                settings,
                for_session,
                after_step=steps,
                record_names=record_names,
            )
        removal = _remove_evacuated_sessions(
            Path(sweep_root.path), sessions, facts.entry_live, gate.sessions, sources
        )
    except (StoreRefused, StoreBusy, OSError) as exc:
        _LOG.warning("worktree-reap: evacuation of %s refused: %s", name, exc)
        return Evacuation(False, (f"{_KEEP} {name}: evacuation refused: {exc}",))
    restore = daemon_cli_command_for_docs("scratch-sweep", "restore")
    parts = [
        ("", result, frozenset(gate.sessions)),
        *((f"{session}/", sub, frozenset[str]()) for session, sub in sessions),
    ]
    archived: list[tuple[str, str]] = []
    unfinished: list[str] = []
    acted = 0
    for prefix, part, ignore in parts:
        part_archived, part_unfinished, part_acted = _read_result(prefix, part, ignore)
        archived.extend(part_archived)
        unfinished.extend(part_unfinished)
        acted += part_acted
    processed = {done for done, _ in sessions}
    unfinished.extend(
        f"{session}: session directory not processed"
        for session in gate.sessions
        if session not in processed
    )
    unfinished.extend(
        f"{session}: a session directory appeared during the run; nothing in it was archived"
        for session in sorted(unapproved)
    )
    unfinished.extend(removal)
    if acted < gate.entries:
        unfinished.append(f"{gate.entries - acted} entries were not acted on")
    lines = [
        f"ARCHIVED {name}: {entry} archive {archive_id}; restore it from the "
        f"main checkout with `{restore} {shlex.quote(archive_id)}`"
        + (f" ({clashes[entry]})" if entry in clashes else "")
        for entry, archive_id in archived
    ]
    lines.extend(f"{_KEEP} {name}: evacuation refused: {reason}" for reason in unfinished)
    return Evacuation(not unfinished, tuple(lines))


def _no_step(_step: str, _name: str) -> None:
    """The default ``after_step``: nothing."""


def _live_in(sources: Any, root: Path, relative_root: str) -> Callable[[str], bool]:
    """Whether an entry of ``root`` (shown to git as ``relative_root``) is in use now."""
    from claude_code_hooks_daemon.core.scratch_archive_facts import entry_in_use

    def entry_live(entry: str) -> bool:
        return entry_in_use(
            entry,
            root=root,
            relative_root=relative_root,
            reading=sources.cwds(),
            background=sources.background(),
        )

    return entry_live


def _mirror_sessions(
    main_root: Path, worktree_root: Path, names: Sequence[str], sources: Any, store: Any
) -> tuple[dict[str, str], dict[str, str], str]:
    """Make each session directory of ``names`` in the main checkout's scratch root.

    Returns ``(record names, clashes, refusal)``: the refusal is "" when every
    session has its directory. ``clashes`` maps ``<session>/<child>`` to the
    note for a child whose name is taken in the main checkout's directory. Restore opens the record's session directory there and
    never creates it, so without this a session child's archive could not come
    back once the worktree is gone (DESIGN.md section 13). The worktree
    session's manifest is carried over (id, birth, checkout, branch; no
    entries: its children are archived), or, when it has none, one is made from
    the directory name with the worktree as its checkout. An existing real
    directory of the name is used as it is.

    When the main checkout already holds a directory for the same session id
    under another name, the children are archived INTO it: ``record names``
    maps the worktree's session directory to that name and its manifest is left
    untouched. A child whose name is already taken there (on disk, or named by
    a live archive record; ``store`` is open and locked by the caller) is
    archived like any other, never replaced or renamed over the existing one
    (N854); the same holds for an existing directory of the worktree's own name.
    """
    from claude_code_hooks_daemon.core.scratch_session import (
        SessionError,
        ensure_session_dir,
        read_manifest,
    )

    record_names: dict[str, str] = {}
    clashes: dict[str, str] = {}
    for session in names:
        existing = main_root / session
        if existing.is_symlink() or (existing.exists() and not existing.is_dir()):
            return record_names, clashes, f"{existing} is not a real directory; restore needs one"
        if existing.is_dir():
            found, taken = _taken_children(worktree_root / session, existing, store)
            if taken:
                return record_names, clashes, taken
            clashes.update(found)
            continue
        manifest = read_manifest(worktree_root / session)
        try:
            if manifest is not None:
                made = ensure_session_dir(
                    main_root,
                    manifest.session_id,
                    now=datetime.fromtimestamp(manifest.born, UTC),
                    checkout=manifest.checkout,
                    branch=manifest.branch,
                    name=session,
                )
            else:
                made = ensure_session_dir(
                    main_root,
                    session.rsplit("-", 1)[1],
                    now=sources.now(),
                    checkout=str(sources.repo.resolve()),
                    branch=None,
                    name=session,
                )
        except SessionError as exc:
            return (
                record_names,
                clashes,
                f"{session}: the main checkout's session directory could not be made: {exc}",
            )
        if made.path.name != session:
            found, taken = _taken_children(worktree_root / session, made.path, store)
            if taken:
                return record_names, clashes, taken
            clashes.update(found)
            record_names[session] = made.path.name
    return record_names, clashes, ""


def _taken_children(source: Path, target: Path, store: Any) -> tuple[dict[str, str], str]:
    """``(clashes, refusal)``: each child of ``source`` already taken in ``target``, by name.

    Taken means on disk in ``target``, or named by a live (not expired) archive
    record under the store lock the caller holds. A taken name is no refusal:
    the worktree's child is archived under its own unique archive id, and the
    existing entry is never replaced, renamed or touched. The note says what a
    restore must find free. ``source``'s own manifest is not a child (it is
    never archived). The refusal is only for a ``source`` that cannot be listed.
    """
    from claude_code_hooks_daemon.core.scratch_archive_expire import expired_ids
    from claude_code_hooks_daemon.core.scratch_session import MANIFEST_NAME

    try:
        children = sorted(item.name for item in source.iterdir())
    except OSError as exc:
        return {}, f"{source}: its children could not be listed: {type(exc).__name__}"
    gone = expired_ids(store.read_events())
    live = {
        record.original_path: record.archive_id
        for record in store.read_index().records
        if record.archive_id not in gone
    }
    clashes: dict[str, str] = {}
    for child in children:
        if child == MANIFEST_NAME:
            continue
        if os.path.lexists(target / child):
            held = f"the main checkout already holds {target / child}"
        else:
            archive_id = live.get(f"{_SCRATCH_RELATIVE}/{target.name}/{child}")
            if archive_id is None:
                continue
            held = f"the main checkout already has a live archive {archive_id} for {target / child}"
        clashes[f"{source.name}/{child}"] = (
            f"{held}; it was not touched, and a restore never overwrites it: move that one "
            "aside before restoring this archive"
        )
    return clashes, ""


def _read_result(
    prefix: str, result: Any, ignore: frozenset[str]
) -> tuple[list[tuple[str, str]], list[str], int]:
    """``(archived (label, id), unfinished reasons, entries acted on)`` of one apply pass.

    ``ignore`` names the session containers of the root pass: judged, never
    packed whole, so their ``not-actionable`` outcome is expected. A killed
    earlier run's claim is listed as a row and finished by resume, not in
    ``entries``: once removed it is archived; renamed back, it is an entry again.
    """
    finished = [
        (f"{prefix}{resumed.name}", resumed.removed.archive_id)
        for resumed in result.resumed
        if resumed.outcome == "removed" and resumed.removed is not None
    ]
    entries = [outcome for outcome in result.entries if outcome.name not in ignore]
    archived = finished + [
        (f"{prefix}{outcome.name}", outcome.archive_id) for outcome in entries if outcome.archive_id
    ]
    unfinished = [
        f"{prefix}{outcome.name}: {outcome.outcome}"
        + (f" ({outcome.reason})" if outcome.reason else "")
        for outcome in entries
        if outcome.outcome != "archived"
    ] + [
        f"{prefix}{resumed.name}: leftover claim {resumed.outcome}"
        + (f" ({resumed.reason})" if resumed.reason else "")
        for resumed in result.resumed
        if resumed.outcome not in _RESUME_DONE
    ]
    if not result.complete:
        reasons = "; ".join(result.incomplete_reasons)
        unfinished.append(f"{prefix or 'root'}: run incomplete: {reasons}")
    return archived, unfinished, len(entries) + len(finished)


def _remove_evacuated_sessions(
    root: Path,
    sessions: Sequence[tuple[str, Any]],
    entry_live: Callable[[str], bool],
    expected: Sequence[str],
    sources: Any,
) -> list[str]:
    """Remove each session directory left holding only its manifest; the reasons one stays.

    Removed by the evacuation itself rather than tolerated by the worktree's
    blockers: only a directory this run has just emptied and proved empty (under
    the session lock, nothing live in it) goes, and one that fails to go keeps
    the worktree with its reason. A directory without a manifest is removed when
    it is empty.
    """
    from claude_code_hooks_daemon.core.scratch_archive_claim import open_dir

    done = {session for session, result in sessions if result.complete}
    reasons: list[str] = []
    try:
        root_fd = open_dir(root)
    except OSError as exc:
        return [f"{root} could not be opened to remove the evacuated sessions: {exc}"]
    try:
        for session in expected:
            if session not in done:
                continue
            reason = _remove_session(root, root_fd, session, entry_live, sources)
            if reason:
                reasons.append(f"{session}: session directory not removed: {reason}")
    finally:
        os.close(root_fd)
    return reasons


def _remove_session(
    root: Path, root_fd: int, session: str, entry_live: Callable[[str], bool], sources: Any
) -> str:
    """ "" when ``session`` was removed, else why it stays (never a half-removed directory).

    Only through :func:`remove_empty_session_dir`, which locks the directory,
    requires it empty and unheld, and checks the name still holds it. A
    directory with no manifest is given one first (the helper refuses without).
    """
    from claude_code_hooks_daemon.core.scratch_session import (
        SessionError,
        read_manifest_reading,
        remove_empty_session_dir,
        write_missing_manifest,
    )

    def held() -> bool:
        return entry_live(session)

    if read_manifest_reading(root / session).manifest is None:
        try:
            write_missing_manifest(
                root / session,
                session.rsplit("-", 1)[1],
                now=sources.now(),
                checkout=str(sources.repo.resolve()),
                branch=None,
            )
        except SessionError as exc:
            return f"no manifest could be written so it could not be removed: {exc}"
    return remove_empty_session_dir(root_fd, session, born_before=math.inf, held=held)
