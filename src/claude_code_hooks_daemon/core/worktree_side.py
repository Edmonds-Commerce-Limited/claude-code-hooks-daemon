"""Classify git worktree records by which side of a shared checkout made them.

One checkout can be shared by a container (mounted at, say, ``/workspace``) and
its host (say ``/home/u/Projects/repo``). Git records a worktree path in
whichever form created it, so from the other side every worktree made over
there looks missing and ``prunable``; a ``git worktree prune`` run here would
delete live work. This module tells the cases apart:

* ``live``: the recorded path exists on this side (the main checkout record is
  always live).
* ``foreign-side``: the recorded path does not exist here, but the same
  worktree is reachable under this side's main checkout root.
* ``truly-gone``: missing, not bound to a local worktree, and its admin
  directory carries an origin marker (``hooks-daemon-origin``) naming exactly
  this side's main checkout. A path prefix is never proof: a host repo can sit
  under this side's main checkout.
* ``unverifiable``: every other missing record (no marker, a marker naming
  another root, no admin entry). It may be live on the other side, so only that
  side can judge it; never act on it from here. Until worktree creation writes
  origin markers, every missing unbound record is ``unverifiable``.

A missing foreign record is bound by its admin entry: the one whose
``<common git dir>/worktrees/<name>/gitdir`` names ``<record>/.git``. Every
split ``P = F + S`` (``F`` a foreign root prefix, ``S`` the non-empty relative
remainder) is then tried, longest ``S`` first, and the candidate
``<main checkout>/S`` is accepted only when its ``.git`` FILE names that same
``worktrees/<name>``. Names are compared, never the other side's full paths.
"""

from __future__ import annotations

import logging
import os
import re
import shlex
import time
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path, PurePath
from typing import Final, Protocol

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.utils.cli_command import whole_reap_command
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import (
    GitResult,
    WorktreeRecord,
    is_meta_worktree,
    load_meta_worktree_spec,
    meta_branch_for_checkout,
    parse_worktree_porcelain,
    read_gitdir_value,
)
from claude_code_hooks_daemon.utils.git_repo import run_git as _run_git

logger = logging.getLogger(__name__)

#: How a keep reason names a commit that goes with the worktree's own record.
_OWN_RECORD_ONLY: Final[str] = "is held only by its own record"

#: Every git call of this module runs with these, so text it parses never depends on
#: the locale (``LANGUAGE`` is blanked: with ``LC_ALL=C`` git ignores it anyway).
_C_LOCALE: Final[dict[str, str]] = {"LC_ALL": "C", "LANGUAGE": ""}


def run_git(cwd: Path, *args: str, timeout: float, stdin_text: str | None = None) -> GitResult:
    """:func:`claude_code_hooks_daemon.utils.git_repo.run_git` in the C locale."""
    return _run_git(cwd, *args, timeout=timeout, env=_C_LOCALE, stdin_text=stdin_text)


#: File in a worktree's admin dir naming the main checkout of the side that made it.
ORIGIN_MARKER_FILE: Final[str] = "hooks-daemon-origin"
_GIT_ENTRY: Final[str] = ".git"
_GITDIR_FILE: Final[str] = "gitdir"
_WORKTREES_DIR: Final[str] = "worktrees"


class WorktreeSide(StrEnum):
    """Which side of a shared checkout a worktree record belongs to."""

    LIVE = "live"
    FOREIGN_SIDE = "foreign-side"
    TRULY_GONE = "truly-gone"
    UNVERIFIABLE = "unverifiable"


@dataclass(frozen=True)
class ClassifiedWorktree:
    """A worktree record with its side.

    Attributes:
        record: The parsed ``git worktree list --porcelain`` record.
        side: The classification.
        local_path: For ``foreign-side``, where the worktree is on this side.
        foreign_root: For ``foreign-side``, the inferred root the record uses.
    """

    record: WorktreeRecord
    side: WorktreeSide
    local_path: Path | None = None
    foreign_root: Path | None = None


def write_origin_marker(common_git_dir: Path, admin_name: str, main_checkout: Path) -> None:
    """Record, in the worktree's admin dir, the main checkout of the side creating it.

    Raises:
        FileNotFoundError: If the admin entry does not exist.
    """
    admin_dir = common_git_dir / _WORKTREES_DIR / admin_name
    if not admin_dir.is_dir():
        raise FileNotFoundError(f"no worktree admin entry: {admin_dir}")
    (admin_dir / ORIGIN_MARKER_FILE).write_text(f"{main_checkout}\n", encoding="utf-8")


def read_origin_marker(common_git_dir: Path, admin_name: str) -> Path | None:
    """The main checkout recorded by :func:`write_origin_marker`, else None.

    An unreadable marker raises ``OSError`` rather than reading as absent.
    """
    marker = common_git_dir / _WORKTREES_DIR / admin_name / ORIGIN_MARKER_FILE
    if not marker.is_file():
        return None
    text = marker.read_text(encoding="utf-8", errors="replace").strip()
    return Path(text) if text else None


def _admin_names_for(recorded: Path, common_git_dir: Path) -> tuple[str, ...]:
    """Admin dir names whose ``gitdir`` back-link names ``recorded``'s ``.git``.

    Git builds the listed worktree path from that file, so the match is exact.
    """
    admin_root = common_git_dir / _WORKTREES_DIR
    if not admin_root.is_dir():
        return ()
    wanted = PurePath(recorded / _GIT_ENTRY)
    names: list[str] = []
    for entry in sorted(admin_root.iterdir()):
        link = entry / _GITDIR_FILE
        if link.is_file():
            text = link.read_text(encoding="utf-8", errors="replace").strip()
            if PurePath(text) == wanted:
                names.append(entry.name)
    return tuple(names)


def _names_admin(candidate: Path, admin_names: tuple[str, ...], common_git_dir: Path) -> bool:
    """Whether ``candidate``'s ``.git`` file names one of ``admin_names`` of THIS repository.

    The gitdir is in the other side's form, so it cannot be compared in full;
    its ``<common dir name>/worktrees/<name>`` tail is what can be verified.
    """
    value = read_gitdir_value(candidate)
    if value is None:
        return False
    target = PurePath(value)
    return (
        target.parent.name == _WORKTREES_DIR
        and target.parent.parent.name == common_git_dir.name
        and target.name in admin_names
    )


def _find_local_counterpart(
    recorded: Path, main_checkout: Path, common_git_dir: Path
) -> tuple[Path, Path] | None:
    """Return ``(local path, foreign root)`` for a record bound to a local worktree."""
    admin_names = _admin_names_for(recorded, common_git_dir)
    if not admin_names:
        return None
    parts = recorded.parts
    for split in range(1, len(parts)):  # longest suffix first
        candidate = main_checkout.joinpath(*parts[split:])
        if _names_admin(candidate, admin_names, common_git_dir):
            return candidate, Path(*parts[:split])
    return None


def _classify_missing(
    record: WorktreeRecord, main_checkout: Path | None, common_git_dir: Path
) -> ClassifiedWorktree:
    """Classify a record whose path does not exist on this side."""
    if main_checkout is None:
        return ClassifiedWorktree(record=record, side=WorktreeSide.UNVERIFIABLE)
    found = _find_local_counterpart(record.path, main_checkout, common_git_dir)
    if found is not None:
        return ClassifiedWorktree(
            record=record,
            side=WorktreeSide.FOREIGN_SIDE,
            local_path=found[0],
            foreign_root=found[1],
        )
    # Only positive proof of origin makes a record truly gone; a path prefix
    # proves nothing (a host repo can live under this side's main checkout).
    # A worktree moved on the other side without `git worktree repair` is out of
    # the model: git on both sides calls it prunable.
    for name in _admin_names_for(record.path, common_git_dir):
        origin = read_origin_marker(common_git_dir, name)
        if origin is not None and PurePath(origin) == PurePath(main_checkout):
            return ClassifiedWorktree(record=record, side=WorktreeSide.TRULY_GONE)
    return ClassifiedWorktree(record=record, side=WorktreeSide.UNVERIFIABLE)


def _path_is_missing(path: Path) -> bool:
    """True only when the OS says the path is absent (ENOENT/ENOTDIR).

    Any other failure (a permission error, say) propagates: it must never
    read as 'gone'.
    """
    try:
        path.stat()
    except (FileNotFoundError, NotADirectoryError):
        return True
    return False


def classify_worktree_records(
    records: tuple[WorktreeRecord, ...],
    main_checkout: Path | None,
    common_git_dir: Path,
) -> tuple[ClassifiedWorktree, ...]:
    """Classify parsed worktree records for the side that owns ``main_checkout``.

    Args:
        records: Parsed records, the main checkout first.
        main_checkout: This side's path of the main checkout, or None for a
            bare repository (its first record is not a checkout root).
        common_git_dir: This side's path of the repository's common git dir.

    Returns:
        One ClassifiedWorktree per record, in order.

    Raises:
        OSError: If a ``.git`` or admin ``gitdir`` file exists but cannot be read.
    """
    classified: list[ClassifiedWorktree] = []
    for index, record in enumerate(records):
        if (index == 0 and main_checkout is not None) or not _path_is_missing(record.path):
            classified.append(ClassifiedWorktree(record=record, side=WorktreeSide.LIVE))
        else:
            classified.append(_classify_missing(record, main_checkout, common_git_dir))
    return tuple(classified)


#: What a report says of a ``foreign-side`` record: only the other side can judge it.
JUDGE_FROM_OTHER_SIDE: Final[str] = (
    "judge from the other side: run the reap inside the container if the container "
    "registered it, or on the host if the host did; this side never removes it"
)
#: What a report says of an ``unverifiable`` record.
COULD_NOT_VERIFY_SIDE: Final[str] = "could not verify which side made it"


class GitOutcome(Protocol):
    """The two fields of a finished git command these helpers read."""

    returncode: int
    stdout: str


#: The git-call shape the classification helpers below take, so a caller keeps its
#: own timeout and budget (``utils.git_repo.run_git`` fits).
RunGitFn = Callable[..., GitOutcome]


def other_side_note(side: WorktreeSide, recorded_path: Path | None = None) -> str | None:
    """The report wording for a record this side must not act on, else None.

    ``foreign-side`` and ``unverifiable`` records may be live work on the other
    side: neither is reaped, pruned, removed or counted as stale from here.
    An ``unverifiable`` record given its ``recorded_path`` also names the one
    per-path route out: removing just that record, for an operator who knows
    this side made it.
    """
    if side is WorktreeSide.FOREIGN_SIDE:
        return JUDGE_FROM_OTHER_SIDE
    if side is WorktreeSide.UNVERIFIABLE:
        if recorded_path is None:
            return COULD_NOT_VERIFY_SIDE
        return (
            f"{COULD_NOT_VERIFY_SIDE}; if this side made it: "
            f"git worktree remove {shlex.quote(str(recorded_path))}"
        )
    return None


def holds_other_side_records(classified: Iterable[ClassifiedWorktree]) -> bool:
    """Whether any record is one this side must not act on (a bare prune would hit it)."""
    return any(other_side_note(item.side) is not None for item in classified)


def read_common_git_dir(repo: Path, run_fn: RunGitFn) -> Path | None:
    """This side's path of ``repo``'s common git dir, or None when git cannot say."""
    result = run_fn(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if result.returncode != 0 or not result.stdout.strip():
        return None
    return Path(result.stdout.strip())


def classify_listing(
    records: tuple[WorktreeRecord, ...], common_git_dir: Path
) -> tuple[ClassifiedWorktree, ...]:
    """Classify an already-parsed listing (main checkout first); empty for no records.

    Raises:
        OSError: As :func:`classify_worktree_records`.
    """
    if not records:
        return ()
    main_checkout = None if records[0].bare else records[0].path
    if main_checkout is not None:
        # The meta worktree is plan state, never work: every module that reaps, evacuates,
        # prunes or judges a worktree reads this listing, so it is left out here once.
        spec = load_meta_worktree_spec(main_checkout)
        records = tuple(
            record
            for index, record in enumerate(records)
            if index == 0 or not is_meta_worktree(record.path, record.branch, spec)
        )
    return classify_worktree_records(records, main_checkout, common_git_dir)


@dataclass(frozen=True)
class MetaBranch:
    """The plans meta branch of a repository, resolved once (``name`` None in ``tree`` storage).

    A caller judging many branches resolves it once and passes it down, so the
    config is parsed once rather than once per branch.
    """

    name: str | None

    def is_branch(self, candidate: str) -> bool:
        """Whether ``candidate`` is the meta branch."""
        return self.name is not None and self.name == candidate


def resolve_meta_branch(repo: Path) -> MetaBranch:
    """The meta branch of the repository ``repo`` is any checkout of (one config read)."""
    return MetaBranch(meta_branch_for_checkout(repo))


def is_meta_branch(repo: Path, name: str) -> bool:
    """Whether ``name`` is the plans meta branch of ``repo``, which no sweep may judge or delete.

    Always False in ``tree`` storage. ``repo`` is any checkout of the repository.
    """
    return resolve_meta_branch(repo).is_branch(name)


def mark_origin(worktree: Path, main_checkout: Path) -> None:
    """Write the origin marker for the worktree just created at ``worktree``.

    The admin entry is the one its ``.git`` file names, so a name git suffixed
    to avoid a clash is still found.

    Raises:
        FileNotFoundError: If ``worktree`` has no ``.git`` file naming an admin entry.
    """
    raw = read_gitdir_value(worktree)
    if raw is None:
        raise FileNotFoundError(f"no worktree .git file naming an admin entry: {worktree}")
    admin_dir = (worktree / raw).resolve()
    write_origin_marker(admin_dir.parent.parent, admin_dir.name, main_checkout)


#: How every spare lock's reason starts; :func:`spare_lock_reason` adds the side.
SPARE_LOCK_PREFIX: Final[str] = "hooks-daemon: may be live on the other side of a shared checkout"
#: A spare lock older than this outlived any prune (each runs inside one
#: handler budget, minutes at most), so its prune is gone and it holds for good.
SPARE_LOCK_STALE_SECONDS: Final[float] = 600.0
#: Below this per-call share of the deadline a prune is not started.
_MIN_STEP_SECONDS: Final[float] = 0.5
#: Calls the reachability check spends reading which remote-tracking refs still hold:
#: the tracking-ref listing, the configured remotes and the remote's live tips.
_LIVE_HOLDER_CALLS: Final[int] = 3
#: Git calls a sparing prune makes, whatever the record count: two listings of
#: two calls each, two asks of what git would prune, one reachability check with its
#: live holder read, then the prune. Locks are files, so they cost none.
_GIT_CALLS: Final[int] = 8 + _LIVE_HOLDER_CALLS
#: Calls left once every record's own check is done: the one reachability check and
#: its live holder read, the second listing (2), the second dry-run and the prune.
_AFTER_RECORDS_CALLS: Final[int] = 5 + _LIVE_HOLDER_CALLS
_WOULD_PRUNE_LINE: Final[re.Pattern[str]] = re.compile(r"^Removing worktrees/(?P<name>.+?): .*$")
#: Sides a prune from here must spare: either may be live on the other side.
_SPARED_SIDES: Final[frozenset[WorktreeSide]] = frozenset(
    {WorktreeSide.FOREIGN_SIDE, WorktreeSide.UNVERIFIABLE}
)
#: The admin-dir file git writes for a locked worktree.
_LOCKED_FILE: Final[str] = "locked"


def spare_lock_reason(main_checkout: Path | None) -> str:
    """The spare-lock reason of the side whose main checkout is ``main_checkout``.

    Each side's locks carry its own root, so a prune only ever counts on, and
    releases, the locks it placed itself.
    """
    return f"{SPARE_LOCK_PREFIX}; pruning from {main_checkout}"


def is_spare_lock(reason: str | None) -> bool:
    """Whether ``reason`` is a spare lock placed by either side's prune."""
    return reason is not None and reason.startswith(SPARE_LOCK_PREFIX)


@dataclass(frozen=True)
class PruneOutcome:
    """What :func:`prune_sparing_other_side` did.

    Attributes:
        pruned: Whether ``git worktree prune`` ran and succeeded.
        spared: Record paths locked for the prune (each unlocked again after).
        problems: Each failure, for the caller to log.
    """

    pruned: bool
    spared: tuple[Path, ...] = ()
    problems: tuple[str, ...] = ()
    unheld: tuple[Path, ...] = ()


def _git_step(repo: Path, timeout: float, *args: str) -> str | None:
    """Run one git step; the failure text, or None on success."""
    result = run_git(repo, *args, timeout=timeout)
    if result.returncode == 0:
        return None
    return f"git {' '.join(args)}: {result.stderr.strip() or f'exit {result.returncode}'}"


class _OutOfTime(Exception):
    """Too little of the caller's deadline is left for the next steps."""


@dataclass(frozen=True)
class _Budget:
    """Shares what is left of a deadline out between the git calls still to make."""

    timeout: float
    deadline: float | None

    def share(self, calls: int, step: str) -> float:
        """A per-call timeout so ``calls`` more calls all fit before the deadline.

        Raises:
            _OutOfTime: When each share would be under :data:`_MIN_STEP_SECONDS`.
        """
        if self.deadline is None:
            return self.timeout
        per_call = min(self.timeout, (self.deadline - time.monotonic()) / calls)
        if per_call < _MIN_STEP_SECONDS:
            raise _OutOfTime(step)
        return per_call


@dataclass(frozen=True)
class _Listing:
    """One classified listing with the paths it was judged from."""

    classified: tuple[ClassifiedWorktree, ...]
    main_checkout: Path | None
    common_git_dir: Path


def _would_prune(repo: Path, timeout: float) -> tuple[str, ...]:
    """The admin names ``git worktree prune`` would remove right now, asked of git.

    Git's own rules decide (a missing folder, a missing ``.git`` file, a missing,
    empty or invalid ``gitdir`` file); they are not re-implemented here.

    Raises:
        RuntimeError: If git fails or prints a line that is not understood, so the
            caller prunes nothing.
    """
    result = run_git(repo, "worktree", "prune", "--dry-run", "--verbose", timeout=timeout)
    if result.returncode != 0:
        detail = result.stderr.strip() or f"exit {result.returncode}"
        raise RuntimeError(f"git worktree prune --dry-run: {detail}")
    names: list[str] = []
    # Git prints each "Removing ..." line on stderr; stdout is read too, so a build
    # that prints there still parses, and any other line fails the parse.
    for line in (*result.stdout.splitlines(), *result.stderr.splitlines()):
        if not line.strip():
            continue
        found = _WOULD_PRUNE_LINE.match(line)
        if found is None:
            raise RuntimeError(f"unexpected line in the prune dry-run: {line[:80]!r}")
        names.append(found.group("name"))
    return tuple(names)


def _directory_names(common_git_dir: Path, names: tuple[str, ...]) -> tuple[str, ...]:
    """``names`` that are directories of the worktrees dir; a stray file holds no commits."""
    root = common_git_dir / _WORKTREES_DIR
    return tuple(name for name in names if (root / name).is_dir())


def _place_run_lock(admin_dir: Path, marker: str) -> bool:
    """Lock ``admin_dir`` with ``marker`` atomically and only when no lock exists.

    The marker is written to a temporary file that is then hard-linked to
    ``locked``: the link appears whole or not at all, and fails when any lock
    exists. Returns whether this call placed the lock.

    Raises:
        OSError: If the file cannot be written or linked.
    """
    temp = admin_dir / f".{_LOCKED_FILE}.{uuid.uuid4().hex}.tmp"
    try:
        temp.write_text(f"{marker}\n", encoding="utf-8")
        try:
            os.link(temp, admin_dir / _LOCKED_FILE)
        except FileExistsError:
            return False
        return True
    finally:
        temp.unlink(missing_ok=True)


def _place_run_locks(
    common_git_dir: Path, skip: set[str], marker: str, placed: list[tuple[Path, Path]]
) -> None:
    """Lock every unlocked registered worktree not named in ``skip``, recording each in ``placed``."""
    root = common_git_dir / _WORKTREES_DIR
    if not root.is_dir():
        return
    for entry in sorted(root.iterdir()):
        if entry.name in skip or not entry.is_dir():
            continue
        if _place_run_lock(entry, marker):
            placed.append((entry, entry))


def _lift_stale_run_locks(common_git_dir: Path, own: str) -> bool:
    """Lift this side's run locks older than :data:`SPARE_LOCK_STALE_SECONDS`, on any record.

    Only a lock whose whole content is this side's run-lock marker format
    (``<own> run <32 hex digits>``) is touched; any other lock, another side's
    run lock included, is left. Returns whether any lock was lifted.

    Raises:
        OSError: If a lock or its age cannot be read, or cannot be removed.
    """
    root = common_git_dir / _WORKTREES_DIR
    if not root.is_dir():
        return False
    pattern = re.compile(re.escape(own) + r" run [0-9a-f]{32}")
    lifted = False
    for entry in sorted(root.iterdir()):
        if not entry.is_dir():
            continue
        lock = entry / _LOCKED_FILE
        if not lock.is_file():
            continue
        text = lock.read_text(encoding="utf-8").strip()
        age = time.time() - lock.stat().st_mtime
        if pattern.fullmatch(text) and age >= SPARE_LOCK_STALE_SECONDS:
            lifted = _lift_lock(entry, text) or lifted
    return lifted


def _lock_age(common_git_dir: Path, record: WorktreeRecord) -> float | None:
    """Seconds since ``record``'s lock was written, or None when no admin entry names it.

    Raises:
        OSError: If the lock cannot be read; the prune is cancelled rather than run.
    """
    for name in _admin_names_for(record.path, common_git_dir):
        written = (common_git_dir / _WORKTREES_DIR / name / _LOCKED_FILE).stat().st_mtime
        return time.time() - written
    return None


def _not_held(item: ClassifiedWorktree, own_reason: str, common_git_dir: Path) -> str | None:
    """Why a record the prune must spare is not safely held by a lock, else None.

    Held: this side's own spare lock, any lock that is not a spare lock (a
    deliberate hold no prune lifts), or another side's spare lock old enough
    that its prune has ended. Another side's fresh spare lock is released when
    that prune finishes, possibly mid-way through this one.
    """
    path = item.record.path
    if not item.record.locked:
        return f"{path} is not locked"
    reason = item.record.lock_reason
    if reason == own_reason or not is_spare_lock(reason):
        return None
    age = _lock_age(common_git_dir, item.record)
    if age is not None and age >= SPARE_LOCK_STALE_SECONDS:
        return None
    return f"another side's prune holds {path}; this prune waits for a later run"


def prune_sparing_other_side(
    repo: Path, *, timeout: float, deadline: float | None = None
) -> PruneOutcome:
    """``git worktree prune`` for ``repo``, sparing every record the other side may own.

    Prune has no per-path form, and git skips a locked record, so each
    ``foreign-side`` or ``unverifiable`` record that is not already locked is
    locked with this side's :func:`spare_lock_reason` for the length of the
    prune and unlocked straight after, whatever the prune did. A lock is git's
    ``locked`` file, written and removed directly (:func:`_place_lock`), so the
    run makes :data:`_GIT_CALLS` git calls however many records it spares. A
    lock that is not a spare lock is never touched. A ``truly-gone`` record
    still carrying a spare lock (an interrupted run) is unlocked first so it is
    pruned, and this side's own leftover spare lock on a spared record is
    released after.

    Nothing is pruned when the records cannot be classified or read, a lock
    cannot be placed, another side's prune is running, the records listed again
    just before the prune show a spared record without a lock, or the deadline
    leaves under :data:`_MIN_STEP_SECONDS` per call. Every registered record not
    already locked and not checked and found safe this run is then locked with a
    marker unique to the run (:func:`_place_run_locks`), so one that turns prunable
    after the check is skipped by git; each is unlocked after, only while its lock
    still reads exactly the marker. Git's own list of what it would prune is
    asked again after those locks, and a registration it names that was not
    checked stops the prune. An entry of the worktrees directory that is not a
    directory is reported by git but holds no commits: it is neither locked nor
    counted as unchecked. Two races remain, each needing the other side to act in
    the moment between the second listing and the prune: a record it adds then is
    not protected, and a stale spare lock of its own that this side relies on may
    be lifted by its next prune then.

    A run killed before its cleanup leaves its run lock on a record, a live one
    too. The next run lifts every run lock of this side older than
    :data:`SPARE_LOCK_STALE_SECONDS` (by its marker format only, never another
    lock) before it starts. During a run, an owner's remove, move or lock of a
    registered worktree can fail briefly because the run lock is in place; that
    is accepted, and the owner retries once the run ends.

    ``timeout`` bounds each git call. With a ``deadline`` (a
    ``time.monotonic()`` value) the time left is shared between the git calls
    still to make, so the whole run fits before it.
    """
    budget = _Budget(timeout, deadline)
    try:
        # Git calls: this listing (2), :data:`_ADMIN_GIT_CALLS` per gone record, the one
        # reachability check, the second listing (2), the prune. Spared records add none.
        listing = _list_and_classify(repo, budget.share(_GIT_CALLS, "the classification"))
    except _OutOfTime as exc:
        return PruneOutcome(
            pruned=False, problems=(f"too little time left before {exc}; nothing was pruned",)
        )
    except (RuntimeError, OSError) as exc:
        return PruneOutcome(pruned=False, problems=(f"worktree records not classified: {exc}",))
    own = spare_lock_reason(listing.main_checkout)
    common = listing.common_git_dir
    problems: list[str] = []
    held: list[tuple[Path, Path]] = []
    run_locked: list[tuple[Path, Path]] = []
    marker = f"{own} run {uuid.uuid4().hex}"
    unheld: dict[Path, str] = {}
    try:
        # A run killed before its cleanup leaves its run lock on any record, live ones
        # too; this side's old ones are lifted first and the records listed again.
        if _lift_stale_run_locks(common, own):
            listing = _list_and_classify(repo, budget.share(_GIT_CALLS - 2, "the classification"))
        # Every registration git would prune is judged, whatever made it prunable.
        # One the listing does not show as gone (its folder is kept but its `.git`
        # file is not, or its `gitdir` file is unusable) is judged by admin dir.
        first = _would_prune(repo, budget.share(_GIT_CALLS - 2, "the prune dry-run"))
        extra = _unlisted_targets(listing, _directory_names(common, first))
        checked = _examined_names(listing, extra)
        unheld = _unheld_detached_heads(repo, listing, budget, problems, extra)
        spared = [
            item
            for item in listing.classified
            if item.side in _SPARED_SIDES or item.record.path in unheld
        ]
        for item in spared:
            if item.record.locked:
                why = _not_held(item, own, common)
                if why is not None:
                    return PruneOutcome(pruned=False, problems=(why,))
        step = budget.share(_GIT_CALLS - 2, "the prune")
        for item in listing.classified:
            if (
                item.side is WorktreeSide.TRULY_GONE
                and item.record.path not in unheld
                and is_spare_lock(item.record.lock_reason)
            ):
                _lift_lock(_admin_dir(common, item.record), item.record.lock_reason)
        for item in spared:
            if item.record.lock_reason == own:
                held.append((item.record.path, _admin_dir(common, item.record)))
            elif not item.record.locked:
                admin = _admin_dir(common, item.record)
                _place_lock(admin, own)
                held.append((item.record.path, admin))
        for key, admin in extra.items():
            if key in unheld:
                _place_lock(admin, own)
                held.append((key, admin))
        again = _list_and_classify(repo, step)
        for item in again.classified:
            if item.side in _SPARED_SIDES or item.record.path in unheld:
                why = _not_held(item, own, again.common_git_dir)
                if why is not None:
                    problems.append(why)
                    return PruneOutcome(pruned=False, problems=tuple(problems))
        # A record that turns prunable from here on is locked, so git skips it: only
        # the records checked this run and found safe are left open to the prune.
        _place_run_locks(common, checked, marker, run_locked)
        would = _directory_names(common, _would_prune(repo, step))
        unchecked = [name for name in would if name not in checked]
        if unchecked:
            problems.append(
                f"{', '.join(unchecked)} became prunable after the commit check; "
                "nothing was pruned this round"
            )
            return PruneOutcome(
                pruned=False, spared=tuple(p for p, _ in held), problems=tuple(problems)
            )
        failure = _git_step(repo, step, "worktree", "prune")
        if failure is not None:
            problems.append(failure)
        return PruneOutcome(
            pruned=failure is None,
            spared=tuple(path for path, _ in held),
            problems=tuple(problems),
            unheld=tuple(unheld),
        )
    except _OutOfTime as exc:
        problems.append(f"too little time left before {exc}; nothing was pruned")
        return PruneOutcome(pruned=False, problems=tuple(problems))
    except (RuntimeError, OSError) as exc:
        problems.append(f"the prune was cancelled: {exc}")
        return PruneOutcome(pruned=False, problems=tuple(problems))
    finally:
        _release_held(held, own)
        _release_held(run_locked, marker)


#: Ref namespaces git keeps in a worktree's own record, so they go when it is pruned.
_PER_WORKTREE_REFS: Final[tuple[str, ...]] = ("refs/worktree/", "refs/bisect/", "refs/rewritten/")
_HEX: Final[frozenset[str]] = frozenset("0123456789abcdef")
_SHA_LENGTHS: Final[frozenset[int]] = frozenset({40, 64})
#: Most reflogs one gone record may carry; more are spared unread, which bounds its git calls.
_MAX_REFLOGS: Final[int] = 6
#: Git calls per reflog: its entries, then the id its oldest surviving entry moved from.
_CALLS_PER_REFLOG: Final[int] = 2
#: Git calls made per gone record besides its reflogs: HEAD's symbolic name and
#: commit, the list of reflogs and the per-worktree ref tips.
_ADMIN_FIXED_CALLS: Final[int] = 5
#: The first git with ``reflog list``.
_REFLOG_LIST_GIT: Final[tuple[int, int]] = (2, 44)
#: Git calls a gone record is budgeted before its reflogs are listed (HEAD's is expected);
#: once they are, the budget is for exactly the calls still to make.
_ADMIN_GIT_CALLS: Final[int] = _ADMIN_FIXED_CALLS + _CALLS_PER_REFLOG
#: Date that precedes every reflog entry: ``<ref>@{<date>}`` is the id the oldest entry moved from.
_BEFORE_ANY_ENTRY: Final[str] = "1970-01-02"
#: The directory only the reftable backend keeps in a registration's admin dir.
_REFTABLE_DIR: Final[str] = "reftable"


def _is_sha(text: str) -> bool:
    return len(text) in _SHA_LENGTHS and _HEX.issuperset(text)


def _admin_git(repo: Path, admin_dir: Path, timeout: float, *args: str) -> str:
    """Run git against one registration's admin dir and return stdout.

    Git reads the registration's HEAD, reflog and per-worktree refs itself, so
    the answer is right on any ref backend.

    Raises:
        ValueError: If git fails or times out.
    """
    result = run_git(repo, f"--git-dir={admin_dir}", *args, timeout=timeout)
    if result.returncode != 0:
        raise ValueError(f"git {args[0]} failed ({result.stderr.strip()[:200]})")
    return result.stdout


def _admin_commits(
    repo: Path, admin_dir: Path, timeout: float, step_for: Callable[[int], float]
) -> tuple[str, ...]:
    """Every commit a registration's own record names, as git reports them.

    ``timeout`` is the per-call share for the calls made before its reflogs are
    known; ``step_for(n)`` is the share once ``n`` more calls are all that is left.

    A prune deletes the registration's HEAD, its HEAD reflog and its per-worktree
    refs (:data:`_PER_WORKTREE_REFS`); any of them can be the only holder of a
    commit. A symbolic HEAD names no commit itself (a branch keeps its own), but
    its reflog is still read. All-zero ids name nothing.

    Raises:
        ValueError: If git fails, or reports something that is not a commit id.
    """
    commits: dict[str, None] = {}

    def take(text: str) -> None:
        for word in text.split():
            if not _is_sha(word):
                raise ValueError(f"not a commit id: {word[:80]!r}")
            if word.strip("0"):
                commits[word] = None

    symbolic = run_git(
        repo, f"--git-dir={admin_dir}", "symbolic-ref", "-q", "HEAD", timeout=timeout
    )
    if symbolic.returncode not in (0, 1):
        raise ValueError(f"git symbolic-ref failed ({symbolic.stderr.strip()[:200]})")
    # Git reads a HEAD reflog only through a HEAD that resolves to a commit.
    head = run_git(
        repo, f"--git-dir={admin_dir}", "rev-parse", "--verify", "-q", "HEAD", timeout=timeout
    )
    if head.returncode != 0:
        target = symbolic.stdout.strip().removeprefix("refs/heads/") or "<branch>"
        raise ValueError(
            f"HEAD names no commit (branch {target!r} does not exist), so git cannot read "
            f"its reflog in {admin_dir}; if its commits matter, run "
            f"`git branch {target} <sha>` with a sha known from elsewhere and the next run "
            "judges it, or once nothing is needed run `git worktree prune` to drop it"
        )
    if symbolic.returncode == 1:
        take(head.stdout)
    tips = _admin_git(
        repo,
        admin_dir,
        timeout,
        "for-each-ref",
        "--format=%(objectname) %(refname)",
        *_PER_WORKTREE_REFS,
    )
    tip_refs: list[str] = []
    for line in tips.splitlines():
        sha, _, name = line.partition(" ")
        take(sha)
        tip_refs.append(name)
    for reflog in _reflog_ids(repo, admin_dir, timeout, tip_refs, step_for):
        take(reflog)
    return tuple(commits)


def _pinned_commits(repo: Path, admin_dir: Path, timeout: float) -> frozenset[str]:
    """The commits a registration's per-worktree refs name now.

    Raises:
        ValueError: If git fails.
    """
    named = _admin_git(
        repo, admin_dir, timeout, "for-each-ref", "--format=%(objectname)", *_PER_WORKTREE_REFS
    )
    return frozenset(named.split())


def _reflog_list_supported(repo: Path, timeout: float) -> bool:
    """Whether the installed git has ``reflog list`` (2.44 and later).

    Raises:
        ValueError: If git fails, times out or reports a version that cannot be read.
    """
    result = run_git(repo, "--version", timeout=timeout)
    found = re.search(r"(\d+)\.(\d+)", result.stdout)
    if result.returncode != 0 or found is None:
        raise ValueError(f"git --version failed ({result.stderr.strip()[:200]})")
    return (int(found.group(1)), int(found.group(2))) >= _REFLOG_LIST_GIT


def _reflog_names(repo: Path, admin_dir: Path, timeout: float, tip_refs: list[str]) -> list[str]:
    """The reflogs a prune of ``admin_dir`` deletes: HEAD's and each per-worktree ref's.

    Git lists them (2.44 and later); a failure or timeout of that listing raises. Only
    on a git older than that are HEAD and the per-worktree refs that exist used, and a
    reflog of a ref already deleted is then not seen.

    Raises:
        ValueError: If git cannot say which version it is, or the listing fails.
    """
    if not _reflog_list_supported(repo, timeout):
        return ["HEAD", *tip_refs]
    listed = _admin_git(repo, admin_dir, timeout, "reflog", "list").split()
    return [name for name in listed if name == "HEAD" or name.startswith(_PER_WORKTREE_REFS)]


def _reflog_ids(
    repo: Path,
    admin_dir: Path,
    timeout: float,
    tip_refs: list[str],
    step_for: Callable[[int], float],
) -> Iterable[str]:
    """Texts of ids, every one an entry of a deleted reflog moved to or from.

    Git prints the id an entry moved to. The id the OLDEST surviving entry moved
    from (an earlier entry expired or deleted) is what ``<ref>@{<date before any
    entry>}`` resolves to, on every ref backend. Where the registration keeps its
    reflogs as files, every entry's two ids are read from the file.

    Raises:
        ValueError: If git fails, a reflog line is unreadable, or there are more
            reflogs than :data:`_MAX_REFLOGS`.
        OSError: If a reflog file cannot be read.
    """
    names = _reflog_names(repo, admin_dir, timeout, tip_refs)
    if len(names) > _MAX_REFLOGS:
        raise ValueError(f"it has {len(names)} reflogs, more than the {_MAX_REFLOGS} that are read")
    timeout = step_for(len(names) * _CALLS_PER_REFLOG)
    texts: list[str] = []
    raw = not (admin_dir / _REFTABLE_DIR).is_dir()
    for name in names:
        shown = _admin_git(repo, admin_dir, timeout, "reflog", "show", "--format=%H", name)
        texts.append(shown)
        if len(shown.split()) > 1 and not raw:
            raise ValueError(
                f"its reflog history cannot be fully read on this ref backend ({name} has "
                f"{len(shown.split())} entries, and git prints no id an interior entry moved "
                f"from); if its commits matter, read `git --git-dir={admin_dir} reflog show "
                f"{name}`, run `git branch <name> <sha>` and the next run judges it, or once "
                "nothing is needed run `git worktree prune` to drop it"
            )
        if shown.split():
            before_all = f"{name}@{{{_BEFORE_ANY_ENTRY}}}"
            texts.append(
                _admin_git(repo, admin_dir, timeout, "rev-parse", "--verify", "-q", before_all)
            )
        if raw:
            for line in (admin_dir / "logs" / name).read_text(encoding="utf-8").splitlines():
                ids = line.split(maxsplit=2)[:2]
                if len(ids) < 2:
                    raise ValueError(f"unreadable reflog line in {name}: {line[:80]!r}")
                texts.append(" ".join(ids))
    return texts


#: The remote's branch tips as one read of it returns them, asked by remote name;
#: None when the remote cannot be read.
LiveHeadsFn = Callable[[str], Mapping[str, str] | None]

_REMOTES_PREFIX = "refs/remotes/"
#: A full commit id (SHA-1 or SHA-256) as a landing target, rather than a ref name.
_COMMIT_ID: Final = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


def stale_tracking_refs(
    repo: Path, timeout: float, live_heads_fn: LiveHeadsFn
) -> tuple[str, ...] | str:
    """The remote-tracking refs that are not at their remote's live tip, or why git failed.

    A tracking ref as last fetched is a memory of the remote, not a holder: it counts
    only while it equals what the remote reports now. A remote that cannot be read
    leaves every one of its refs stale, and so does a namespace no configured remote
    owns, which is never asked for (#803).
    """
    listing = run_git(
        repo,
        "for-each-ref",
        "--format=%(objectname) %(refname)",
        _REMOTES_PREFIX.rstrip("/"),
        timeout=timeout,
    )
    if listing.returncode != 0:
        return f"its remote-tracking refs could not be listed ({listing.stderr.strip()[:200]})"
    if not listing.stdout.strip():
        return ()
    names = run_git(repo, "remote", timeout=timeout)
    if names.returncode != 0:
        return f"its remotes could not be listed ({names.stderr.strip()[:200]})"
    # The longest name first: a remote may be called `team/a` beside one called `team`.
    owners = sorted(names.stdout.splitlines(), key=len, reverse=True)
    stale: list[str] = []
    for line in listing.stdout.splitlines():
        sha, _, ref = line.partition(" ")
        name = ref.removeprefix(_REMOTES_PREFIX)
        remote = next((owner for owner in owners if name.startswith(f"{owner}/")), None)
        heads = None if remote is None else live_heads_fn(remote)
        if remote is None or heads is None or heads.get(name[len(remote) + 1 :]) != sha:
            stale.append(ref)
    return tuple(stale)


def _rev_list_unheld(
    repo: Path,
    commits: tuple[str, ...],
    timeout: float,
    not_holders: Sequence[str] = (),
) -> GitResult:
    """``git rev-list`` printing each of ``commits`` that no ordinary ref reaches.

    ``not_holders`` are full ref names that do not count as holders.
    """
    return run_git(
        repo,
        "rev-list",
        # `--all` would count every worktree's HEAD, the gone one's included, as
        # holding its own commit, so only refs/* count, less the per-worktree
        # namespaces the prune deletes. git reads --stdin after the whole command
        # line, so the second --not turns the ids positive again.
        "--not",
        *(f"--exclude={prefix}*" for prefix in _PER_WORKTREE_REFS),
        *(f"--exclude={ref}" for ref in not_holders),
        "--glob=refs/*",
        "--not",
        "--stdin",
        timeout=timeout,
        stdin_text="\n".join(commits) + "\n",
    )


def unique_commit_reason(
    repo: Path,
    worktree: Path,
    *,
    timeout: float,
    live_heads_fn: LiveHeadsFn,
    covered_fn: Callable[[str], bool] | None = None,
    landed_on: Sequence[str] = (),
    dropped: Sequence[str] = (),
) -> str | None:
    """Why removing a linked worktree could lose a commit, or None when it cannot.

    ``covered_fn`` (#696) answers True for a commit a recorded no-value removal already
    judged (see :mod:`conceded_removals`): such a commit is not counted as lost.

    ``landed_on`` (#832) are refs (the default branch, declared integration lines): a
    commit saved on one (its patch landed, or a clean merge of saved parents; see
    :func:`unlanded_commits`) is not counted as lost either. A comparison git cannot
    answer keeps the worktree.

    ``dropped`` are full names of refs that go with the removal, so they hold nothing: the
    ones the command that removes the worktree deletes itself (#1121).

    A removal deletes the registration's HEAD, HEAD reflog and per-worktree refs
    (:data:`_PER_WORKTREE_REFS`), the same record a prune deletes, so this asks the
    same question of the same data (:func:`_admin_commits`, then one ``rev-list``):
    does any commit they name lack a holder among the ordinary refs. Anything git
    cannot answer counts as a reason to keep the worktree.

    A remote-tracking ref is a holder only when it equals its remote's live tip, read
    through ``live_heads_fn``: one that lags or leads the remote (a commit the remote has
    since dropped) holds nothing, and an unread remote holds nothing. Every removal route
    passes it, because a later pruning fetch deletes a stale tracking ref and whatever
    only it held.
    """
    found = run_git(worktree, "rev-parse", "--absolute-git-dir", timeout=timeout)
    admin = found.stdout.strip()
    if found.returncode != 0 or not admin:
        return "its git directory could not be read"
    return _unique_admin_commit(
        repo,
        Path(admin),
        timeout=timeout,
        live_heads_fn=live_heads_fn,
        covered_fn=covered_fn,
        landed_on=landed_on,
        dropped=dropped,
    )


def own_record_way_out(worktree: Path, reason: str) -> str:
    """What clears a keep ``reason`` of :func:`unique_commit_reason`, as text to follow it.

    Empty for a reason that names no commit: what could not be read has no such route. The
    whole reap pins what the HEAD reflog names, so a commit only a per-worktree ref holds
    needs a tag there too.
    """
    if _OWN_RECORD_ONLY not in reason:
        return ""
    where = shlex.quote(str(worktree))
    return (
        f". Keep such a commit with `git -C {where} tag --no-sign <name> <commit>`; or, when "
        f"the worktree's own work has landed, remove it with "
        f"`{whole_reap_command(worktree.name)}`, which keeps the commits its HEAD reflog names "
        "for 14 days (one that only a per-worktree ref holds needs the tag first)"
    )


def gone_unique_commit_reason(
    repo: Path,
    recorded: Path,
    *,
    timeout: float,
    live_heads_fn: LiveHeadsFn,
    covered_fn: Callable[[str], bool] | None = None,
    landed_on: Sequence[str] = (),
    dropped: Sequence[str] = (),
) -> str | None:
    """:func:`unique_commit_reason` for a registration whose directory ``recorded`` is gone.

    Its admin entry is all that is left to read, found by the path git recorded.
    """
    common = read_common_git_dir(repo, lambda cwd, *argv: run_git(cwd, *argv, timeout=timeout))
    if common is None:
        return "the git common dir could not be read"
    names = _admin_names_for(recorded, common)
    if len(names) != 1:
        return f"no single worktree admin entry names {recorded}"
    return _unique_admin_commit(
        repo,
        common / _WORKTREES_DIR / names[0],
        timeout=timeout,
        live_heads_fn=live_heads_fn,
        covered_fn=covered_fn,
        landed_on=landed_on,
        dropped=dropped,
    )


def _unique_admin_commit(
    repo: Path,
    admin: Path,
    *,
    timeout: float,
    live_heads_fn: LiveHeadsFn,
    covered_fn: Callable[[str], bool] | None,
    landed_on: Sequence[str],
    dropped: Sequence[str],
) -> str | None:
    """The one judgement behind both callers above, on the admin entry ``admin``."""
    try:
        commits = _admin_commits(repo, admin, timeout, lambda _calls: timeout)
        pinned = _pinned_commits(repo, admin, timeout)
    except (OSError, ValueError) as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"worktree_side: the record {admin} could not be read, so it is kept",
        )
        return f"its HEAD, reflog or per-worktree refs could not be read ({exc})"
    if not commits:
        return None
    stale = stale_tracking_refs(repo, timeout, live_heads_fn)
    if isinstance(stale, str):
        return stale
    stale = (*stale, *dropped)
    listed = _rev_list_unheld(repo, commits, timeout, stale)
    if listed.returncode != 0:
        return f"its commits could not be checked ({listed.stderr.strip()[:200]})"
    # Every commit no surviving ref reaches, not only the ones the record names: the
    # record's tips hold their ancestors, and a landed patch on a tip saves none of them.
    unheld = [
        sha
        for sha in dict.fromkeys(listed.stdout.split())
        if covered_fn is None or not covered_fn(sha)
    ]
    # A chain longer than the comparison cap is kept, never partly compared (fails closed).
    # Imported here: scratch_worktree_release imports this module at load (import cycle).
    from claude_code_hooks_daemon.core.scratch_worktree_release import PATCH_COMPARISONS

    targets = (
        _surviving_targets(repo, landed_on, stale, timeout)
        if unheld and len(unheld) <= PATCH_COMPARISONS
        else []
    )
    if unheld and targets:
        unlanded = _unlanded_by_equivalence(repo, unheld, targets, timeout, pinned)
        if unlanded is None:
            return "its commits could not be compared with the landing targets (git failed)"
        unheld = unlanded
    if unheld:
        return f"commit {unheld[0]} {_OWN_RECORD_ONLY} (HEAD, reflog or per-worktree refs)"
    return None


def _surviving_targets(
    repo: Path, landed_on: Sequence[str], stale: Sequence[str], timeout: float
) -> list[str]:
    """The ``landed_on`` targets that still save anything: no stale ref, a held commit id.

    A tracking ref the live remote does not confirm saves nothing. A target given as a
    commit id (a remote tip read earlier) counts only while a surviving ref still holds
    it, so a remote that has since dropped it cannot save a commit. An id whose holders
    cannot be read is dropped: the worktree is then kept, as without targets.
    """
    kept: list[str] = []
    for target in landed_on:
        if target in stale:
            continue
        if _COMMIT_ID.fullmatch(target):
            holders = run_git(
                repo, "for-each-ref", "--contains", target, "--format=%(refname)", timeout=timeout
            )
            if holders.returncode != 0 or not any(
                ref and ref not in stale and not ref.startswith(_PER_WORKTREE_REFS)
                for ref in holders.stdout.split()
            ):
                continue
        kept.append(target)
    return kept


def _unlanded_by_equivalence(
    repo: Path,
    commits: Sequence[str],
    landed_on: Sequence[str],
    timeout: float,
    pinned: frozenset[str],
) -> list[str] | None:
    """The ``commits`` no ``landed_on`` ref saves (see :func:`unlanded_commits`); None if unread.

    Each commit is compared as its own tip, so commits on separate histories (a HEAD and
    an older reflog line) cannot hide one another. A ``pinned`` commit was given its ref on
    purpose, so it is not saved for being empty.
    """
    # Imported here: scratch_worktree_release imports this module at load (import cycle).
    from claude_code_hooks_daemon.core.scratch_worktree_release import unlanded_commits

    def run(*argv: str) -> GitResult:
        return run_git(repo, *argv, timeout=timeout)

    unlanded: list[str] = []
    for sha in commits:
        result = unlanded_commits(run, sha, [sha], landed_on, empty_saved=sha not in pinned)
        if result is None:
            return None
        unlanded.extend(result)
    return unlanded


def _unheld_detached_heads(
    repo: Path,
    listing: _Listing,
    budget: _Budget,
    problems: list[str],
    extra: dict[Path, Path] | None = None,
) -> dict[Path, str]:
    """The ``truly-gone`` records holding a commit no ref reaches, or that cannot be judged.

    Pruning deletes a registration's HEAD, HEAD reflog and per-worktree refs, so a
    commit only they name would become unreachable. Each gone record's commits are
    asked of git (:func:`_admin_commits`), then all go to ONE ``git rev-list``
    excluding every ref under ``refs/`` except the per-worktree namespaces
    (``--all`` would count the gone worktree's own HEAD) and the remote-tracking refs
    that are not at their remote's live tip (:func:`stale_tracking_refs`; an unread
    remote holds nothing, so a commit only its refs reach spares the record). A record with a commit in
    the output is returned (path -> why), as is any git cannot answer for, and all
    of them when the rev-list fails or times out. Each is named in ``problems`` with the
    ``git branch <name> <sha>`` that lets the next run prune it. The caller locks
    them so the prune skips them. ``extra`` (admin dir -> admin dir) names further
    registrations git would prune that are not ``truly-gone`` records, judged the
    same way and reported under their admin dir.

    Raises:
        _OutOfTime: When the deadline leaves too little for the check and the prune.
    """
    unheld: dict[Path, str] = {}
    commits: dict[Path, tuple[str, ...]] = {}
    gone: list[tuple[Path, Path | None]] = []
    for item in listing.classified:
        if item.side is WorktreeSide.TRULY_GONE:
            names = _admin_names_for(item.record.path, listing.common_git_dir)
            only = listing.common_git_dir / _WORKTREES_DIR / names[0] if len(names) == 1 else None
            gone.append((item.record.path, only))
    gone.extend((key, admin) for key, admin in (extra or {}).items())
    for index, (path, admin_dir) in enumerate(gone):
        # Later records are budgeted at their expected calls; one with more reflogs
        # finds less time left when its turn comes and is refused by `share`.
        after = (len(gone) - index - 1) * _ADMIN_GIT_CALLS + _AFTER_RECORDS_CALLS
        step = budget.share(_ADMIN_FIXED_CALLS + after, "the reachability check")

        def step_for(calls: int, after: int = after) -> float:
            return budget.share(calls + after, "the reachability check")

        try:
            if admin_dir is None:
                raise FileNotFoundError(f"no single worktree admin entry names {path}")
            found = _admin_commits(repo, admin_dir, step, step_for)
        except (OSError, ValueError) as exc:
            log_and_continue(
                logger,
                exc,
                reason=f"worktree_side: the HEAD, reflog or refs of {path} could not be read, "
                "so it is reported unheld and locked against the prune",
            )
            unheld[path] = f"its HEAD, reflog or per-worktree refs could not be read ({exc})"
        else:
            if found:
                commits[path] = found
    if commits:
        from claude_code_hooks_daemon.core.worktree_reaping import LiveReads

        step = budget.share(_AFTER_RECORDS_CALLS, "the reachability check")
        stale = stale_tracking_refs(repo, step, LiveReads(repo, timeout=step))
        if isinstance(stale, str):
            unheld.update(dict.fromkeys(commits, stale))
            problems.extend(f"{path} spared, not pruned: {why}" for path, why in unheld.items())
            return unheld
        every = tuple(dict.fromkeys(sha for shas in commits.values() for sha in shas))
        result = _rev_list_unheld(repo, every, step, stale)
        if result.returncode != 0:
            why = f"its commits could not be checked ({result.stderr.strip()})"
            unheld.update(dict.fromkeys(commits, why))
        else:
            lost = set(result.stdout.split())
            for path, shas in commits.items():
                held_by_nothing = [sha for sha in shas if sha in lost]
                if held_by_nothing:
                    unheld[path] = (
                        f"commit(s) {', '.join(held_by_nothing)} are held by no ref and go "
                        "with it; run "
                        + "; ".join(f"`git branch <name> {sha}`" for sha in held_by_nothing)
                        + " and the next run prunes it"
                    )
    problems.extend(f"{path} spared, not pruned: {why}" for path, why in unheld.items())
    return unheld


def _admin_dir(common_git_dir: Path, record: WorktreeRecord) -> Path:
    """The one admin dir of ``record``.

    Raises:
        FileNotFoundError: If no admin entry, or more than one, names the record.
    """
    names = _admin_names_for(record.path, common_git_dir)
    if len(names) != 1:
        raise FileNotFoundError(f"no single worktree admin entry names {record.path}: {names}")
    return common_git_dir / _WORKTREES_DIR / names[0]


def _place_lock(admin_dir: Path, reason: str) -> None:
    """Lock the worktree as ``git worktree lock --reason`` does, never over another lock.

    Git keeps a worktree's lock as the ``locked`` file in its admin dir, the
    reason as its content (gitrepository-layout). Writing it directly costs no
    git call per record; exclusive creation refuses when anybody locked it first.

    Raises:
        FileExistsError: If the worktree was locked after it was listed.
        OSError: If the file cannot be written.
    """
    lock = admin_dir / _LOCKED_FILE
    try:
        with lock.open("x", encoding="utf-8") as handle:
            handle.write(f"{reason}\n")
    except FileExistsError:
        raise
    except OSError:
        # An empty or partial `locked` file reads to git as a deliberate hold
        # nobody owns; never leave one.
        lock.unlink(missing_ok=True)
        raise


def _lift_lock(admin_dir: Path, reason: str | None) -> bool:
    """Remove ``admin_dir``'s lock when its reason is still exactly ``reason``.

    Returns whether it was removed. A lock changed since it was read is left.

    Raises:
        OSError: If the lock cannot be read or removed (a missing one is not an error).
    """
    lock = admin_dir / _LOCKED_FILE
    try:
        current = lock.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return False
    if current != reason:
        return False
    lock.unlink()
    return True


def _release_held(held: list[tuple[Path, Path]], own: str) -> None:
    """Lift this side's lock from every ``(reported path, admin dir)`` in ``held``; never raise."""
    for path, admin in held:
        try:
            _lift_lock(admin, own)
        except OSError as exc:
            log_and_continue(
                logger,
                exc,
                reason=(
                    f"worktree_side: this side's spare lock on {path} stays "
                    "until its next prune or the owner's removal; a lock left in place "
                    "only delays a prune, and every other held lock must still be lifted"
                ),
            )


def _unlisted_targets(listing: _Listing, would_prune: tuple[str, ...]) -> dict[Path, Path]:
    """Admin dirs git would prune that no gone record of the listing stands for.

    Keyed by the admin dir, which is also what a report names. A record classed
    live whose ``.git`` file is missing, or one the listing cannot show at all
    (an unusable ``gitdir`` file), is only found this way. Records of the other
    side are left out: they are locked against the prune, not judged.
    """
    covered: set[str] = set()
    for item in listing.classified:
        if item.side is not WorktreeSide.LIVE:
            covered.update(_admin_names_for(item.record.path, listing.common_git_dir))
    root = listing.common_git_dir / _WORKTREES_DIR
    return {root / name: root / name for name in would_prune if name not in covered}


def _examined_names(listing: _Listing, extra: dict[Path, Path]) -> set[str]:
    """Admin names whose commits this run checks: gone records and the unlisted ones."""
    names = {admin.name for admin in extra.values()}
    for item in listing.classified:
        if item.side is WorktreeSide.TRULY_GONE:
            names.update(_admin_names_for(item.record.path, listing.common_git_dir))
    return names


def release_spare_lock(repo: Path, record: WorktreeRecord, *, timeout: float) -> bool:
    """Unlock ``record`` when it carries a spare lock from either side's prune.

    The owning side calls this before removing its worktree, so another side's
    prune, interrupted or running, never blocks that removal. Any other lock is
    left alone. Returns whether a lock was released.
    """
    if not is_spare_lock(record.lock_reason):
        return False
    failure = _git_step(repo, timeout, "worktree", "unlock", str(record.path))
    if failure is not None:
        logger.warning("worktree_side: %s", failure)
        return False
    return True


def _required_git_output(repo: Path, timeout: float, *args: str) -> str:
    result = run_git(repo, *args, timeout=timeout)
    output = result.stdout.strip() if result.returncode == 0 else ""
    if not output:
        raise RuntimeError(f"git {' '.join(args)} gave no output in {repo}")
    return output


def _list_and_classify(repo: Path, timeout: float) -> _Listing:
    """Two git calls, each bounded by ``timeout``: list, then the common git dir."""
    records = parse_worktree_porcelain(
        _required_git_output(repo, timeout, "worktree", "list", "--porcelain")
    )
    common = Path(
        _required_git_output(
            repo, timeout, "rev-parse", "--path-format=absolute", "--git-common-dir"
        )
    )
    main_checkout = None if records[0].bare else records[0].path
    return _Listing(
        classified=classify_worktree_records(records, main_checkout, common),
        main_checkout=main_checkout,
        common_git_dir=common,
    )


def classify_worktrees(
    repo: Path, *, timeout: float = Timeout.GIT_CONTEXT
) -> tuple[ClassifiedWorktree, ...]:
    """Run git for ``repo`` (any of its worktrees) and classify every record.

    ``timeout`` applies to each of the two git calls.

    Raises:
        RuntimeError: If git cannot list the worktrees or find the git dir.
    """
    return _list_and_classify(repo, timeout).classified
