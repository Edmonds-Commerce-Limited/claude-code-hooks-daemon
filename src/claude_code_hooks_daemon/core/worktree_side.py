"""Classify git worktree records by which side of a shared checkout made them.

One checkout can be shared by a container (mounted at, say, ``/workspace``) and
its host (say ``/home/u/Projects/repo``). Git records a worktree path in
whichever form created it, so from the other side every worktree made over
there looks missing and ``prunable``; a ``git worktree prune`` run here would
delete live work. This module tells the three cases apart:

* ``live``: the recorded path exists on this side (the main checkout record is
  always live).
* ``foreign-side``: the recorded path does not exist here, but the same
  worktree is reachable under this side's main checkout root.
* ``truly-gone``: missing here and not found by that remapping.

Detection needs no configuration. For a missing record path ``P`` every split
``P = F + S`` is tried (``F`` a foreign root prefix, ``S`` the non-empty
relative remainder). The candidate ``C = <main checkout> / S`` proves the
record foreign-side when ``C``'s ``.git`` FILE names an admin directory
``.../worktrees/<name>`` and ``<common git dir>/worktrees/<name>`` exists. The
comparison is by admin name only: the gitdir path itself is in the other side's
form.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path, PurePath
from typing import Final

from claude_code_hooks_daemon.utils.git_repo import (
    WorktreeRecord,
    parse_worktree_porcelain,
    run_git,
)

_GIT_ENTRY: Final[str] = ".git"
_GITDIR_PREFIX: Final[str] = "gitdir:"
_WORKTREES_DIR: Final[str] = "worktrees"


class WorktreeSide(StrEnum):
    """Which side of a shared checkout a worktree record belongs to."""

    LIVE = "live"
    FOREIGN_SIDE = "foreign-side"
    TRULY_GONE = "truly-gone"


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


def _admin_name(checkout: Path) -> str | None:
    """The ``<name>`` of the ``worktrees/<name>`` admin dir a ``.git`` file names."""
    git_file = checkout / _GIT_ENTRY
    if not git_file.is_file():
        return None
    for line in git_file.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = line.strip()
        if stripped.startswith(_GITDIR_PREFIX):
            target = PurePath(stripped[len(_GITDIR_PREFIX) :].strip())
            if len(target.parts) >= 2 and target.parent.name == _WORKTREES_DIR:
                return target.name
            return None
    return None


def _find_local_counterpart(
    recorded: Path, main_checkout: Path, common_git_dir: Path
) -> tuple[Path, Path] | None:
    """Return ``(local path, foreign root)`` for a missing record, else None."""
    parts = recorded.parts
    for split in range(len(parts) - 1, 0, -1):
        foreign_root = Path(*parts[:split])
        candidate = main_checkout.joinpath(*parts[split:])
        name = _admin_name(candidate)
        if name is not None and (common_git_dir / _WORKTREES_DIR / name).is_dir():
            return candidate, foreign_root
    return None


def classify_worktree_records(
    records: tuple[WorktreeRecord, ...],
    main_checkout: Path,
    common_git_dir: Path,
) -> tuple[ClassifiedWorktree, ...]:
    """Classify parsed worktree records for the side that owns ``main_checkout``.

    Args:
        records: Parsed records, the main checkout first.
        main_checkout: This side's path of the main checkout.
        common_git_dir: This side's path of the repository's common git dir.

    Returns:
        One ClassifiedWorktree per record, in order.

    Raises:
        OSError: If a candidate's ``.git`` file exists but cannot be read.
    """
    classified: list[ClassifiedWorktree] = []
    for index, record in enumerate(records):
        if index == 0 or record.path.exists():
            classified.append(ClassifiedWorktree(record=record, side=WorktreeSide.LIVE))
            continue
        found = _find_local_counterpart(record.path, main_checkout, common_git_dir)
        if found is None:
            classified.append(ClassifiedWorktree(record=record, side=WorktreeSide.TRULY_GONE))
        else:
            classified.append(
                ClassifiedWorktree(
                    record=record,
                    side=WorktreeSide.FOREIGN_SIDE,
                    local_path=found[0],
                    foreign_root=found[1],
                )
            )
    return tuple(classified)


def _git_stdout(repo: Path, *args: str) -> str:
    result = run_git(repo, *args)
    if result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed in {repo}: {result.stderr.strip()}")
    return result.stdout


def classify_worktrees(repo: Path) -> tuple[ClassifiedWorktree, ...]:
    """Run git for ``repo`` (any of its worktrees) and classify every record.

    Raises:
        RuntimeError: If git cannot list the worktrees or find the git dir.
    """
    records = parse_worktree_porcelain(_git_stdout(repo, "worktree", "list", "--porcelain"))
    if not records:
        raise RuntimeError(f"git listed no worktrees for {repo}")
    common = _git_stdout(repo, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()
    return classify_worktree_records(records, records[0].path, Path(common))
