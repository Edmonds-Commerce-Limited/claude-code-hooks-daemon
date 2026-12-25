"""Which submodule holds a branch or a worktree the superproject does not have (GitHub #644).

The branch tools read the repository they are run for. A name that lives in one of its
submodules is no typo, so the answer to an unknown name says where it is. Only the submodules
``.gitmodules`` lists and that are checked out are asked, and only after the name was not
found. A submodule git cannot read is passed over: this only adds words to a refusal.
"""

from __future__ import annotations

import os
import shlex
from collections.abc import Iterator
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs
from claude_code_hooks_daemon.utils.git_repo import parse_worktree_porcelain, run_git

_MODULES_FILE: Final[str] = ".gitmodules"


def _submodules(repo: Path) -> Iterator[tuple[str, Path]]:
    """``(path as recorded, directory)`` of each submodule of ``repo`` that is checked out."""
    if not (repo / _MODULES_FILE).is_file():
        return
    listed = run_git(
        repo, "config", "--file", _MODULES_FILE, "-z", "--get-regexp", r"^submodule\..*\.path$"
    )
    if listed.returncode != 0:
        return
    for entry in filter(None, listed.stdout.split("\0")):
        path = entry.partition("\n")[2]
        directory = Path(os.path.normpath(repo / path))
        if path and os.path.lexists(directory / ".git"):
            yield path, directory


def submodule_with_branch(repo: Path, name: str) -> str | None:
    """The recorded path of the first submodule with a local branch ``name``, or None."""
    for path, directory in _submodules(repo):
        found = run_git(directory, "show-ref", "--verify", "--quiet", f"refs/heads/{name}")
        if found.returncode == 0:
            return path
    return None


def submodule_with_worktree(repo: Path, name: str) -> tuple[str, Path] | None:
    """The first submodule (recorded path, directory) with a linked worktree ``name``, or None.

    ``name`` is a directory name or a full path, as ``worktree-reap --only`` takes it.
    """
    for path, directory in _submodules(repo):
        listing = run_git(directory, "worktree", "list", "--porcelain")
        if listing.returncode != 0:
            continue
        for record in parse_worktree_porcelain(listing.stdout)[1:]:
            if name in (record.path.name, str(record.path)):
                return path, directory
    return None


def branch_note(repo: Path, name: str) -> str:
    """What to add to "not a local branch" when a submodule has the branch, else empty."""
    path = submodule_with_branch(repo, name)
    if path is None:
        return ""
    return (
        f" here; the submodule {path} has a branch of this name, and no daemon route covers a "
        "submodule's branch yet"
    )


def worktree_note(repo: Path, name: str) -> str:
    """What to add to "no agent worktree named" when it is a submodule's, else empty."""
    found = submodule_with_worktree(repo, name)
    if found is None:
        return ""
    path, directory = found
    command = daemon_cli_command_for_docs(
        "worktree-reap",
        "--reap",
        "--whole",
        "--project-root",
        shlex.quote(str(directory)),
        "--only",
        shlex.quote(name),
    )
    return f" It is a worktree of the submodule {path}: once its work has landed, run `{command}`."
