"""The linked worktrees of a clone, read from the clone's git directory (GitHub #1135).

Git is not asked: the clone is not trusted yet when its worktrees are looked up, and a listing
git prints would have to be split at line breaks a folder name may hold.
"""

from __future__ import annotations

import os
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.utils.path_containment import path_is_relative_to, path_relative_to

_GITDIR: Final[str] = "gitdir"
_POINTER: Final[str] = "gitdir: "


@dataclass(frozen=True)
class LinkedTree:
    """One linked worktree: its folder, and the directory git keeps for it in the clone."""

    place: Path
    admin: Path

    def problem(self, project: Path) -> str | None:
        """Why it cannot be judged as a worktree in ``project``, or None."""
        if (self.admin / "locked").exists():
            return "is locked"
        pointer = self.place / ".git"
        if not pointer.is_file() or not self._points_back(pointer):
            return "is not at its place any more: see `git worktree prune` and `repair` there"
        real = Path(os.path.realpath(self.place))
        root = os.path.realpath(project)
        if real != self.place or real == Path(root) or not path_is_relative_to(real, root):
            return "lies outside the project or behind a link"
        return None

    def after_move(self, clone: Path, moved: Path) -> LinkedTree:
        """The same worktree once its clone was renamed from ``clone`` to ``moved``."""

        def new(path: Path) -> Path:
            return (
                moved / path_relative_to(path, clone) if path_is_relative_to(path, clone) else path
            )

        return LinkedTree(place=new(self.place), admin=new(self.admin))

    def _points_back(self, pointer: Path) -> bool:
        text = pointer.read_text(encoding="utf-8", errors="surrogateescape").rstrip("\n")
        named = self.place / text.removeprefix(_POINTER)
        return text.startswith(_POINTER) and os.path.realpath(named) == os.path.realpath(self.admin)


def linked_trees(git_dir: Path) -> tuple[LinkedTree, ...]:
    """Every linked worktree the clone with ``git_dir`` has a record of.

    Raises:
        OSError: A record could not be read.
    """
    records = git_dir / "worktrees"
    if not records.is_dir():
        return ()
    found = []
    for admin in sorted(records.iterdir()):
        record = admin / _GITDIR
        # Without a record of its place it is one that cannot be judged: LinkedTree.problem.
        named = (
            record.read_text(encoding="utf-8", errors="surrogateescape").rstrip("\n")
            if record.is_file()
            else ".git"
        )
        found.append(LinkedTree(Path(os.path.normpath(admin / named)).parent, admin))
    return tuple(found)


def holds_only(folder: Path, trees: Collection[Path]) -> bool:
    """True when ``folder`` is one of ``trees`` or holds nothing but them.

    Raises:
        OSError: A folder on the way could not be read.
    """

    def refuse(exc: OSError) -> None:
        raise exc

    if folder.is_symlink() or not folder.is_dir():
        return False
    met = False
    for directory, folders, files in os.walk(folder, onerror=refuse):
        if Path(directory) in trees:
            met = True
            folders.clear()
        elif files or any((Path(directory) / name).is_symlink() for name in folders):
            return False
    return met


__all__ = ["LinkedTree", "holds_only", "linked_trees"]
