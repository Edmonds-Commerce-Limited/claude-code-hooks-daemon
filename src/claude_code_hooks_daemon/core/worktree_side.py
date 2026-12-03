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
* ``truly-gone``: missing, and the recorded path is in this side's own form
  (under the main checkout), so it is provably gone.
* ``unverifiable``: missing here, outside this side's own form and not bound
  to any local worktree. It may be live on the other side, so only that side
  can judge it; never act on it from here.

A missing foreign record is bound by its admin entry: the one whose
``<common git dir>/worktrees/<name>/gitdir`` names ``<record>/.git``. Every
split ``P = F + S`` (``F`` a foreign root prefix, ``S`` the non-empty relative
remainder) is then tried, longest ``S`` first, and the candidate
``<main checkout>/S`` is accepted only when its ``.git`` FILE names that same
``worktrees/<name>``. Names are compared, never the other side's full paths.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path, PurePath
from typing import Final

from claude_code_hooks_daemon.utils.git_repo import (
    WorktreeRecord,
    git_output,
    parse_worktree_porcelain,
    read_gitdir_value,
)
from claude_code_hooks_daemon.utils.path_containment import path_is_relative_to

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
    if path_is_relative_to(record.path, main_checkout):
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
