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
import time
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path, PurePath
from typing import Final

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.utils.git_repo import (
    WorktreeRecord,
    parse_worktree_porcelain,
    read_gitdir_value,
    run_git,
)

logger = logging.getLogger(__name__)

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


#: The reason on the short lock that spares a record from this side's prune.
SPARE_LOCK_REASON: Final[str] = "hooks-daemon: may be live on the other side of a shared checkout"
#: Sides a prune from here must spare: either may be live on the other side.
_SPARED_SIDES: Final[frozenset[WorktreeSide]] = frozenset(
    {WorktreeSide.FOREIGN_SIDE, WorktreeSide.UNVERIFIABLE}
)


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


def _git_step(repo: Path, timeout: float, *args: str) -> str | None:
    """Run one git step; the failure text, or None on success."""
    result = run_git(repo, *args, timeout=timeout)
    if result.returncode == 0:
        return None
    return f"git {' '.join(args)}: {result.stderr.strip() or f'exit {result.returncode}'}"


class _OutOfTime(Exception):
    """The caller's deadline passed before the next step."""


def _step_timeout(timeout: float, deadline: float | None, step: str) -> float:
    """``timeout`` capped by the time left before ``deadline``; raises when none is left."""
    if deadline is None:
        return timeout
    left = deadline - time.monotonic()
    if left <= 0:
        raise _OutOfTime(step)
    return min(timeout, left)


def prune_sparing_other_side(
    repo: Path, *, timeout: float, deadline: float | None = None
) -> PruneOutcome:
    """``git worktree prune`` for ``repo``, sparing every record the other side may own.

    Prune has no per-path form, and git skips a locked record, so each
    ``foreign-side`` or ``unverifiable`` record that is not already locked is
    locked with :data:`SPARE_LOCK_REASON` for the length of the prune and
    unlocked straight after, whatever the prune did. A lock somebody else
    placed is never touched. A ``truly-gone`` record still carrying the spare
    lock (left by an interrupted run) is unlocked first so it is pruned.

    Nothing is pruned when the records cannot be classified, a lock fails or
    ``deadline`` (a ``time.monotonic()`` value) passes first: sparing cannot
    then be guaranteed. ``timeout`` applies to each git call, capped by the
    deadline; the closing unlocks always run, on ``timeout`` alone.
    """
    try:
        classified = classify_worktrees(
            repo, timeout=_step_timeout(timeout, deadline, "the classification")
        )
    except (RuntimeError, OSError, _OutOfTime) as exc:
        return PruneOutcome(pruned=False, problems=(f"worktree records not classified: {exc}",))
    problems: list[str] = []
    locked: list[Path] = []
    try:
        for item in classified:
            if (
                item.side is WorktreeSide.TRULY_GONE
                and item.record.lock_reason == SPARE_LOCK_REASON
            ):
                failure = _git_step(
                    repo,
                    _step_timeout(timeout, deadline, "a stale unlock"),
                    "worktree",
                    "unlock",
                    str(item.record.path),
                )
                if failure is not None:
                    problems.append(failure)
        for item in classified:
            if item.side in _SPARED_SIDES and not item.record.locked:
                path = item.record.path
                failure = _git_step(
                    repo,
                    _step_timeout(timeout, deadline, "a spare lock"),
                    "worktree",
                    "lock",
                    "--reason",
                    SPARE_LOCK_REASON,
                    str(path),
                )
                if failure is not None:
                    problems.append(failure)
                    return PruneOutcome(pruned=False, problems=tuple(problems))
                locked.append(path)
        failure = _git_step(
            repo, _step_timeout(timeout, deadline, "the prune"), "worktree", "prune"
        )
        if failure is not None:
            problems.append(failure)
        return PruneOutcome(pruned=failure is None, spared=tuple(locked), problems=tuple(problems))
    except _OutOfTime as exc:
        problems.append(f"the deadline passed before {exc}; nothing was pruned")
        return PruneOutcome(pruned=False, problems=tuple(problems))
    finally:
        for path in locked:
            failure = _git_step(repo, timeout, "worktree", "unlock", str(path))
            if failure is not None:
                logger.warning("worktree_side: could not unlock spared record: %s", failure)


def release_spare_lock(repo: Path, path: Path, *, timeout: float) -> bool:
    """Unlock the worktree at ``path`` when it carries :data:`SPARE_LOCK_REASON`.

    The owning side calls this before removing its worktree, so an interrupted
    prune on the other side can never block that removal. Any other lock is
    left alone. Returns whether a lock was released.
    """
    listing = run_git(repo, "worktree", "list", "--porcelain", timeout=timeout)
    if listing.returncode != 0:
        logger.warning("worktree_side: git worktree list failed: %s", listing.stderr.strip())
        return False
    wanted = path.resolve()
    for record in parse_worktree_porcelain(listing.stdout):
        if record.path.resolve() == wanted and record.lock_reason == SPARE_LOCK_REASON:
            failure = _git_step(repo, timeout, "worktree", "unlock", str(record.path))
            if failure is None:
                return True
            logger.warning("worktree_side: %s", failure)
            return False
    return False


def _required_git_output(repo: Path, timeout: float, *args: str) -> str:
    result = run_git(repo, *args, timeout=timeout)
    output = result.stdout.strip() if result.returncode == 0 else ""
    if not output:
        raise RuntimeError(f"git {' '.join(args)} gave no output in {repo}")
    return output


def classify_worktrees(
    repo: Path, *, timeout: float = Timeout.GIT_CONTEXT
) -> tuple[ClassifiedWorktree, ...]:
    """Run git for ``repo`` (any of its worktrees) and classify every record.

    ``timeout`` applies to each of the two git calls.

    Raises:
        RuntimeError: If git cannot list the worktrees or find the git dir.
    """
    records = parse_worktree_porcelain(
        _required_git_output(repo, timeout, "worktree", "list", "--porcelain")
    )
    common = _required_git_output(
        repo, timeout, "rev-parse", "--path-format=absolute", "--git-common-dir"
    )
    main_checkout = None if records[0].bare else records[0].path
    return classify_worktree_records(records, main_checkout, Path(common))
