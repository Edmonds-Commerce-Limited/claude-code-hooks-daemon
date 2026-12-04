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

import shlex
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path, PurePath
from typing import Final, Protocol

from claude_code_hooks_daemon.utils.git_repo import (
    WorktreeRecord,
    git_output,
    parse_worktree_porcelain,
    read_gitdir_value,
)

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
JUDGE_FROM_OTHER_SIDE: Final[str] = "judge from the other side"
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
    return classify_worktree_records(records, main_checkout, common_git_dir)


def _required_git_output(repo: Path, *args: str) -> str:
    output = git_output(repo, *args)
    if output is None:
        raise RuntimeError(f"git {' '.join(args)} gave no output in {repo}")
    return output


def classify_worktrees(repo: Path) -> tuple[ClassifiedWorktree, ...]:
    """Run git for ``repo`` (any of its worktrees) and classify every record.

    Raises:
        RuntimeError: If git cannot list the worktrees or find the git dir.
    """
    records = parse_worktree_porcelain(
        _required_git_output(repo, "worktree", "list", "--porcelain")
    )
    common = _required_git_output(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
    main_checkout = None if records[0].bare else records[0].path
    return classify_worktree_records(records, main_checkout, Path(common))
