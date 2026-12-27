"""The submodules of a clone, read from the clone's git directory (GitHub #1135).

Git keeps the repository of a submodule in ``modules`` of the git directory it belongs to, and
the repository of a submodule's submodule in ``modules`` of that one. What is found there is
listed whether the clone still records it or not. Git is asked for one thing only, the folder a
repository names as its own, with no config but that one file read: the clone is not trusted yet.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.utils.path_containment import path_is_relative_to, path_relative_to

_MODULES: Final[str] = "modules"
_POINTER: Final[str] = "gitdir: "


@dataclass(frozen=True)
class Submodule:
    """One submodule: its repository, and the folder the repository names as its own."""

    git_dir: Path
    #: The folder as the repository's config writes it; None when it names none.
    named: str | None
    #: Its folder below the clone, or the name of its repository when it names none there.
    name: str

    @property
    def place(self) -> Path:
        """The folder it is checked out in, or would be."""
        return Path(os.path.normpath(self.git_dir / (self.named or ".")))

    def problem(self, clone: Path) -> str | None:
        """Why it cannot be judged as a submodule of ``clone``, or None."""
        pointer = self.place / ".git"
        if self.named is None or not pointer.is_file():
            return "is not checked out at its place, so it is not judged"
        text = pointer.read_text(encoding="utf-8", errors="surrogateescape").rstrip("\n")
        back = text.removeprefix(_POINTER)
        if Path(self.named).is_absolute() or Path(back).is_absolute():
            return "is named by an absolute path, so it cannot be judged once it is moved"
        top, real = os.path.realpath(clone), os.path.realpath(self.place)
        below = path_relative_to(self.place, clone) if self._is_below(clone) else None
        if below is None or real != str(Path(top) / below):
            return "lies outside the clone or behind a link"
        if not text.startswith(_POINTER) or os.path.realpath(self.place / back) != os.path.realpath(
            self.git_dir
        ):
            return "has another repository at its place, so it is not judged"
        return None

    def _is_below(self, clone: Path) -> bool:
        return self.place != clone and path_is_relative_to(self.place, clone)


def submodules(git_dir: Path, clone: Path) -> tuple[tuple[Submodule, ...], tuple[Path, ...]]:
    """Every submodule of ``clone``, by place, and what lies among their repositories and is none.

    Raises:
        OSError: A folder could not be read.
    """
    found, strays = repositories_below(git_dir)
    listed = (_submodule(repository, git_dir, clone) for repository in found)
    return tuple(sorted(listed, key=lambda one: one.name)), strays


def repositories_below(git_dir: Path) -> tuple[tuple[Path, ...], tuple[Path, ...]]:
    """The submodules' repositories below ``git_dir``, theirs too, and what else lies there.

    Raises:
        OSError: A folder could not be read.
    """
    found: list[Path] = []
    strays: list[Path] = []
    waiting = [git_dir / _MODULES]
    while waiting:
        folder = waiting.pop()
        if not folder.is_dir():
            continue
        for item in sorted(folder.iterdir()):
            if item.is_symlink() or not item.is_dir():
                strays.append(item)
            elif _is_repository(item):
                found.append(item)
                waiting.append(item / _MODULES)
            else:
                # A name with a slash in it is a folder in a folder.
                waiting.append(item)
    return tuple(found), tuple(strays)


def _is_repository(folder: Path) -> bool:
    """True for a git directory, by the two things every one has."""
    return (folder / "HEAD").is_file() and (folder / "objects").is_dir()


def _submodule(repository: Path, git_dir: Path, clone: Path) -> Submodule:
    asked = run_git(
        clone,
        *("config", "--file", str(repository / "config"), "--no-includes"),
        *("--get", "core.worktree"),
    )
    named = asked.stdout.rstrip("\n") if asked.returncode == 0 else None
    one = Submodule(repository, named, path_relative_to(repository, git_dir).as_posix())
    if named is None or not path_is_relative_to(one.place, clone):
        return one
    return Submodule(repository, named, path_relative_to(one.place, clone).as_posix())


__all__ = ["Submodule", "repositories_below", "submodules"]
