"""Hand the existing worktree predicates to :func:`worktree_verdict.judge_worktree`.

Plan 00646 Task 2.1. ``worktree-reap`` and the session and stop lines build
:class:`WorktreeFacts` here, so the lock, liveness and ownership reads, the reap
problems and the removal blockers are each read by the code that already owned
them and the verdict is decided in one place.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

from claude_code_hooks_daemon.core import agent_ownership
from claude_code_hooks_daemon.core.branch_cleanup import blockers_line
from claude_code_hooks_daemon.core.worktree_reaping import (
    RunGit,
    WorktreeState,
    problems_text,
    reap_problems,
)
from claude_code_hooks_daemon.core.worktree_verdict import WorktreeFacts
from claude_code_hooks_daemon.utils.git_repo import run_git

_LIST_FAILED = "git worktree list failed, so a lock cannot be ruled out"
_LIVENESS_UNKNOWN = "liveness unknown: no process working directory could be read"


def tip_on_a_remote(path: Path, *, run_fn: RunGit = run_git) -> bool:
    """Whether a remote-tracking ref holds the worktree's HEAD; False when git cannot say."""
    result = run_fn(
        path, "for-each-ref", "--contains", "HEAD", "--format=%(refname)", "refs/remotes/"
    )
    return result.returncode == 0 and bool(result.stdout.strip())


def facts_for_state(
    state: WorktreeState,
    *,
    holds: agent_ownership.RunningHolds,
    locked_paths: frozenset[Path] | None,
    liveness_known: bool,
    blockers: Callable[[Path], Sequence[str]],
    unstarted: Callable[[], str | None],
    run_fn: RunGit = run_git,
    foreign_side: bool = False,
) -> WorktreeFacts:
    """The facts for one collected worktree.

    ``locked_paths`` is None when ``git worktree list`` failed, and
    ``liveness_known`` False when no process working directory could be read:
    each is a fact nobody read, so the verdict is a human's.
    """
    human: str | None = None
    held: str | None = None
    if locked_paths is None:
        human = _LIST_FAILED
    elif not liveness_known:
        human = _LIVENESS_UNKNOWN
    else:
        held = agent_ownership.ownership_refusal(
            state.branch or "",
            state.path,
            locked=state.path in locked_paths,
            holds=holds,
            harness_directory=False,
        )
    problems = reap_problems(state)
    return WorktreeFacts(
        name=state.name,
        problems=problems,
        problems_text=problems_text(state, problems),
        blockers=lambda: blockers(state.path),
        describe_blockers=lambda found: blockers_line(state.path, found),
        unstarted=unstarted,
        unpushed=lambda: not tip_on_a_remote(state.path, run_fn=run_fn),
        human=human,
        held=held,
        foreign_side=foreign_side,
    )
