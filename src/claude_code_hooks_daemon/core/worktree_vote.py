"""A worktree with uncommitted changes, as the subject of a no-value vote (GitHub #1199).

The vote's records name a branch and its tip. A worktree takes the branch's place under a
name no branch can have (:func:`subject_of`), and the commit of its present state takes
the place of the tip (:mod:`worktree_snapshot`). A verdict thus covers what its voters saw
and nothing written later.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

import yaml

from claude_code_hooks_daemon.core.worktree_snapshot import Snapshot, SnapshotError, snapshot
from claude_code_hooks_daemon.utils.git_repo import (
    WorktreeRecord,
    main_checkout_of,
    parse_worktree_porcelain,
    run_git,
)

#: git refuses a colon in the name of a branch.
_PREFIX: Final = "worktree:"


class NoWorktreeError(SnapshotError):
    """The repository has no linked worktree of that name."""


def subject_of(name: str) -> str:
    """What the vote's records call the worktree whose folder is ``name``."""
    return f"{_PREFIX}{name}"


def name_of(subject: str) -> str | None:
    """The folder name of the worktree ``subject`` means; None for a branch."""
    return subject.removeprefix(_PREFIX) if subject.startswith(_PREFIX) else None


def is_subject(name: str) -> bool:
    """Whether ``name`` means a worktree, not a branch."""
    return name.startswith(_PREFIX)


def removal_command(subject: str) -> str:
    """The command that carries out an agreed removal of ``subject``."""
    return "worktree-reap --reap --whole" if is_subject(subject) else "delete-branch"


def state_of(repo: Path, subject: str) -> Snapshot:
    """The state of the worktree ``subject`` as it is now.

    Raises:
        NoWorktreeError: No linked worktree has that folder name.
        SnapshotError: More than one has it, or its state cannot be put to a vote.
    """
    from claude_code_hooks_daemon.daemon.files_in_git_cli import protected_in

    path = _record_of(repo, name_of(subject) or "").path
    main = main_checkout_of(repo)
    try:
        protected = protected_in(main)
    except (OSError, RuntimeError, ValueError, yaml.YAMLError) as exc:
        raise SnapshotError(
            f"which files are protected could not be read ({type(exc).__name__}), so none is"
        ) from exc
    return snapshot(
        path, is_protected=lambda name: protected(path / name) or protected(main / name)
    )


def branch_of(repo: Path, subject: str) -> str | None:
    """The branch the worktree ``subject`` has checked out; None when it is detached."""
    return _record_of(repo, name_of(subject) or "").branch


def _record_of(repo: Path, name: str) -> WorktreeRecord:
    listing = run_git(repo, "worktree", "list", "--porcelain")
    if listing.returncode != 0:
        raise SnapshotError(f"the worktrees could not be listed: {listing.stderr.strip()}")
    linked = [
        record
        for record in parse_worktree_porcelain(listing.stdout)[1:]
        if record.path.name == name and record.path.is_dir()
    ]
    if not linked:
        raise NoWorktreeError(f"no linked worktree is named {name!r}")
    if len(linked) > 1:
        raise SnapshotError(f"more than one worktree is named {name!r}")
    return linked[0]
