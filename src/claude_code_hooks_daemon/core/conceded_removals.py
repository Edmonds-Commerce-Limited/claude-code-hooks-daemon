"""A recorded no-value removal as a proof that a worktree's commits hold no value (#696).

The branch-removal ledger (``branches.reject.ledger_path``) records every removal the
no-value vote made, with the tip the vote judged. Such a removal covers a commit only
when every commit in it was judged: the commit equals the judged tip or is an ancestor
of it. A commit with anything beyond the judged tip is never covered.

A worktree on a branch counts only a removal of that same branch: a verdict on another
branch says nothing about this one. A detached worktree has no branch, so any removal
counts, by its tip alone. A removal git refused is no removal. A ledger that cannot be
read, a judged tip this clone lacks, or a git failure proves nothing.

The worktree reap and the merged-worktree disposal share this one record with the
verdict route, so a worktree whose commits a defender already conceded can be reaped.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import run_git

if TYPE_CHECKING:
    from claude_code_hooks_daemon.config.models import BranchesConfig

_LOG = logging.getLogger(__name__)

#: The proof tier a covered commit is reported with.
CONCEDED_TIER: Final[str] = "conceded"
#: ``git merge-base --is-ancestor`` exits 0 when the first commit is an ancestor (or equal).
_IS_ANCESTOR: Final[int] = 0


@dataclass(frozen=True)
class ConcededRemoval:
    """The recorded removal that judged a commit: the branch removed and its judged tip."""

    branch: str
    tip: str

    def describe(self) -> str:
        """How a report names this proof."""
        return (
            f"every commit in it was judged no value by the recorded removal of "
            f"{self.branch} at {self.tip[:12]}"
        )


#: Asks whether a commit (on a branch, or None when detached) is covered by a removal.
ConcededFn = Callable[[str, "str | None"], "ConcededRemoval | None"]


def conceded_removal(
    repo: Path,
    commit: str,
    branch: str | None,
    *,
    ledger_paths: Sequence[Path],
    run_fn: Callable[..., Any] = run_git,
) -> ConcededRemoval | None:
    """The recorded removal whose judged tip covers ``commit``, or None.

    ``branch`` is the worktree's branch, or None when it is detached. Every ledger in
    ``ledger_paths`` is read; one that is missing holds nothing, one that is damaged
    proves nothing from any of them.
    """
    from claude_code_hooks_daemon.core.branch_reject import RejectError, read_ledger

    lines = []
    for path in dict.fromkeys(ledger_paths):
        try:
            lines.extend(read_ledger(path))
        except RejectError as exc:
            log_and_continue(
                _LOG, exc, reason=f"{path}: the removal ledger is unreadable, so it proves nothing"
            )
            return None
    for line in lines:
        if branch is not None and line.branch != branch:
            continue
        covered = run_fn(repo, "merge-base", "--is-ancestor", commit, line.tip)
        if covered.returncode == _IS_ANCESTOR:
            return ConcededRemoval(branch=line.branch, tip=line.tip)
    return None


def project_ledger_paths(repo: Path, config: BranchesConfig) -> tuple[Path, ...]:
    """The ledgers a removal of ``repo``'s branches may be recorded in.

    The ledger is tracked, so each checkout holds its own copy: the main checkout's, where
    the route writes it, and ``repo``'s own when that is a linked worktree.
    """
    from claude_code_hooks_daemon.core.branch_reject import RejectError, main_checkout

    relative = config.reject.ledger_path
    paths = [repo / relative]
    try:
        paths.insert(0, main_checkout(repo) / relative)
    except RejectError as exc:
        log_and_continue(
            _LOG, exc, reason=f"{repo}: no main checkout, so only its own ledger is read"
        )
    return tuple(dict.fromkeys(paths))


def conceded_removal_fn(
    repo: Path, config: BranchesConfig, *, run_fn: Callable[..., Any] = run_git
) -> ConcededFn:
    """A :data:`ConcededFn` reading ``repo``'s ledgers at the moment it is asked."""

    def prove(commit: str, branch: str | None) -> ConcededRemoval | None:
        return conceded_removal(
            repo, commit, branch, ledger_paths=project_ledger_paths(repo, config), run_fn=run_fn
        )

    return prove
