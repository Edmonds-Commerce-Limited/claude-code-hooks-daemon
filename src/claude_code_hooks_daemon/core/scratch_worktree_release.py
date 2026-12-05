"""Whether a registered worktree inside scratch may be released by the scratch sweep (N880).

A sub-agent that runs ``git worktree add --detach`` under its session's scratch
directory leaves a registered worktree there. ``branch-sweep`` only removes one that
holds a merged branch, so a detached one was held for ever. It may be released, its
loose files archived first, when nothing about it can be lost:

- no branch is checked out (a branch is ``branch-sweep``'s to remove once merged);
- its HEAD commit is reachable from some ref, so no commit goes with it;
- no tracked file has a staged or unstaged change, and none is a gitlink (whose state
  ``status`` does not report);

Untracked content needs no check here: the sweep archives the whole entry before the
registration is removed, and the daemon's own runtime stores in it are regenerable.

:func:`worktree_hold` answers with what holds the worktree, or ``""`` when it may go.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core.worktree_side import (
    classify_worktrees,
    mark_origin,
    prune_sparing_other_side,
)
from claude_code_hooks_daemon.utils.git_repo import GitResult

#: Runs git in the worktree: ``run("status", ...)``.
WorktreeGit = Callable[..., GitResult]

_HEADS: Final[str] = "refs/heads/"
_SHORT_SHA: Final[int] = 12
_GITLINK_MODE: Final[str] = "160000 "
#: Ref namespaces git stores in the worktree's own record, so they go when it is pruned.
_PER_WORKTREE_REFS: Final[tuple[str, ...]] = ("refs/worktree/", "refs/bisect/", "refs/rewritten/")
#: ``status --porcelain=v1 -z`` records are ``XY path``.
_STATUS_PATH_OFFSET: Final[int] = 3

BRANCH_HOLD: Final[str] = (
    "has branch {branch} checked out: branch-sweep removes it once the branch is merged"
)
UNREADABLE_HOLD: Final[str] = "could not be checked for release ({what} failed): left in place"
UNHELD_HEAD_HOLD: Final[str] = (
    "is detached at {sha}, which no ref holds (a ref private to the worktree, such as "
    "refs/worktree/* or refs/bisect/*, is deleted with it), so removing it would lose that commit: "
    "run `git branch <name> {sha}` in it so a ref holds it, and the scratch sweep then "
    "releases it"
)
DIRTY_HOLD: Final[str] = (
    "is detached but has uncommitted tracked changes ({first}): commit or discard "
    "them in it, and the scratch sweep then releases it"
)
GITLINK_HOLD: Final[str] = (
    "is detached but holds {count} gitlink(s) whose state is not proved, first {first}: "
    "remove it by hand once checked"
)
#: Added to the reasons of an actionable entry that holds a releasable worktree.
RELEASE_REASON: Final[str] = (
    "holds a detached worktree whose HEAD a ref holds and with no tracked change: "
    "its files are archived first, then its registration is pruned"
)
POINTER_HOLD: Final[str] = (
    "has a .git pointer that names no worktree record of this project: not released"
)


def worktree_hold(run: WorktreeGit) -> str:
    """What holds the worktree ``run`` operates in, or ``""`` when the sweep may release it."""
    head = run("symbolic-ref", "-q", "HEAD")
    if head.returncode == 0:
        return BRANCH_HOLD.format(branch=head.stdout.strip().removeprefix(_HEADS))
    if head.returncode != 1:
        return UNREADABLE_HOLD.format(what="symbolic-ref HEAD")
    revision = run("rev-parse", "--verify", "-q", "HEAD^{commit}")
    sha = revision.stdout.strip()
    if revision.returncode != 0 or not sha:
        return UNREADABLE_HOLD.format(what="rev-parse HEAD")
    holders = run("for-each-ref", "--contains", sha, "--format=%(refname)")
    if holders.returncode != 0:
        return UNREADABLE_HOLD.format(what="for-each-ref --contains")
    # Run on the worktree's record, git also lists the refs kept inside it, which the prune
    # deletes with the record: only a shared ref keeps the commit.
    if not any(
        ref and not ref.startswith(_PER_WORKTREE_REFS) for ref in holders.stdout.splitlines()
    ):
        return UNHELD_HEAD_HOLD.format(sha=sha[:_SHORT_SHA])
    status = run("status", "--porcelain=v1", "-z", "--untracked-files=no")
    if status.returncode != 0:
        return UNREADABLE_HOLD.format(what="status")
    changed = [record for record in status.stdout.split("\0") if record]
    if changed:
        return DIRTY_HOLD.format(first=changed[0][_STATUS_PATH_OFFSET:])
    staged = run("ls-files", "--stage", "-z")
    if staged.returncode != 0:
        return UNREADABLE_HOLD.format(what="ls-files --stage")
    gitlinks = [
        record.partition("\t")[2]
        for record in staged.stdout.split("\0")
        if record.startswith(_GITLINK_MODE)
    ]
    if gitlinks:
        return GITLINK_HOLD.format(count=len(gitlinks), first=gitlinks[0])
    return ""


@dataclass(frozen=True)
class WorktreeRelease:
    """The two git-side steps around archiving a releasable worktree's entry.

    The tree is archived and removed by the sweep, which leaves its record stale, so
    ``git worktree remove`` has nothing left to remove: the record is pruned instead,
    through the project's own side-sparing prune. That prune only takes a record proved
    to belong to this side of a shared checkout, and a worktree made by plain
    ``git worktree add`` carries no such proof, so :meth:`mark` writes it while the
    tree still exists here.
    """

    project_root: Path

    def mark(self, worktree: Path) -> None:
        """Record that ``worktree`` is this side's own (the proof the prune needs).

        Raises:
            RuntimeError: If git cannot list the project's worktrees.
            OSError: If the marker cannot be written.
        """
        listing = classify_worktrees(self.project_root)
        if not listing:
            raise RuntimeError("git listed no worktree of the project")
        mark_origin(worktree, listing[0].record.path)

    def prune(self) -> str:
        """Prune the stale records; returns a note for the apply result."""
        outcome = prune_sparing_other_side(self.project_root, timeout=Timeout.GIT_WORKTREE)
        if not outcome.pruned:
            reasons = "; ".join(outcome.problems) or "no reason given"
            return (
                f"an archived worktree's registration was not pruned ({reasons}): "
                "run `hooks-daemon worktree-prune`"
            )
        return "the registrations of the archived worktrees were pruned"


__all__ = [
    "BRANCH_HOLD",
    "DIRTY_HOLD",
    "GITLINK_HOLD",
    "POINTER_HOLD",
    "RELEASE_REASON",
    "UNHELD_HEAD_HOLD",
    "UNREADABLE_HOLD",
    "WorktreeGit",
    "WorktreeRelease",
    "worktree_hold",
]
