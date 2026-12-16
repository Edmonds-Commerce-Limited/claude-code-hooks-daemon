"""A detached worktree is judged against the LIVE default tip, never the tracking ref as fetched.

A commit pushed to the default and then dropped from the remote (a rewind, with no fetch
since) is held by the stale tracking ref alone. The reaper must not read that ref as a
holder: a tracking ref counts only when it equals what the remote reports now, and a
remote that cannot be read proves nothing.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core.worktree_reaping import (
    WorktreeState,
    collect_worktree_states,
    proof_base_ref,
    reap_refusal_reason,
    reap_worktree,
)
from claude_code_hooks_daemon.core.worktree_side import unique_commit_reason

_ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
}


def git(cwd: Path, *args: str) -> str:
    """Run git in ``cwd``; a failure raises."""
    done = subprocess.run(
        ["git", *args], cwd=cwd, env=_ENV, capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


class Setup:
    """A clone, its bare origin, and a detached worktree whose commit was pushed to main."""

    def __init__(self, tmp_path: Path) -> None:
        self.tmp_path = tmp_path
        self.origin = tmp_path / "origin.git"
        git(tmp_path, "init", "--bare", "-b", "main", str(self.origin))
        self.work = tmp_path / "work"
        git(tmp_path, "clone", str(self.origin), str(self.work))
        git(self.work, "checkout", "-B", "main")
        (self.work / "a.txt").write_text("a")
        git(self.work, "add", "a.txt")
        git(self.work, "commit", "-m", "a")
        git(self.work, "push", "-u", "origin", "main")
        self.base = git(self.work, "rev-parse", "HEAD")
        self.tree = self.work / ".claude" / "worktrees" / "agent-det"
        git(self.work, "worktree", "add", "--detach", str(self.tree))
        (self.tree / "x.txt").write_text("x")
        git(self.tree, "add", "x.txt")
        git(self.tree, "commit", "-m", "x")
        self.x = git(self.tree, "rev-parse", "HEAD")
        git(self.tree, "push", "origin", "HEAD:main")

    def rewind_origin(self) -> None:
        """Drop X from the remote's main; the clone's tracking ref is not fetched."""
        git(self.origin, "update-ref", "refs/heads/main", self.base)

    def state(self) -> WorktreeState:
        """The collected state of the worktree, judged the way ``worktree-reap`` does."""
        base = proof_base_ref(self.work, "main", remote="origin")
        assert base == "refs/remotes/origin/main"
        states = collect_worktree_states(
            self.work, base, age_fn=lambda _path: 7200.0, process_cwds_fn=dict
        )
        assert len(states) == 1
        return states[0]


@pytest.fixture
def setup(tmp_path: Path) -> Setup:
    return Setup(tmp_path)


def _reap(setup: Setup, state: WorktreeState) -> bool:
    return reap_worktree(setup.work, state, blockers_fn=lambda _path: ()).removed


def test_control_a_commit_the_live_default_holds_is_reaped(setup: Setup) -> None:
    state = setup.state()
    assert reap_refusal_reason(state) is None
    assert _reap(setup, state)
    assert not setup.tree.exists()


def test_a_commit_dropped_from_the_remote_keeps_the_worktree(setup: Setup) -> None:
    setup.rewind_origin()
    assert git(setup.work, "rev-parse", "refs/remotes/origin/main") == setup.x
    state = setup.state()
    assert reap_refusal_reason(state) is not None
    assert not _reap(setup, state)
    assert setup.tree.exists()
    assert git(setup.tree, "rev-parse", "HEAD") == setup.x


def test_the_removal_alone_keeps_a_commit_only_a_stale_tracking_ref_holds(setup: Setup) -> None:
    state = setup.state()
    setup.rewind_origin()
    outcome = reap_worktree(setup.work, state, blockers_fn=lambda _path: ())
    assert not outcome.removed
    assert setup.tree.exists()


def test_an_unreadable_remote_keeps_the_worktree(setup: Setup) -> None:
    setup.origin.rename(setup.tmp_path / "moved.git")
    state = setup.state()
    reason = reap_refusal_reason(state)
    assert reason is not None
    assert "remote unread" in reason
    assert not _reap(setup, state)
    assert setup.tree.exists()


def test_unique_commit_reason_counts_a_tracking_ref_only_at_the_live_tip(setup: Setup) -> None:
    setup.rewind_origin()
    live = unique_commit_reason(
        setup.work,
        setup.tree,
        timeout=Timeout.GIT_WORKTREE,
        live_heads_fn=lambda _remote: {"main": setup.base},
    )
    assert live is not None
    assert setup.x in live


def test_unique_commit_reason_with_an_unread_remote_holds_nothing(setup: Setup) -> None:
    reason = unique_commit_reason(
        setup.work, setup.tree, timeout=Timeout.GIT_WORKTREE, live_heads_fn=lambda _remote: None
    )
    assert reason is not None
    assert setup.x in reason


def test_unique_commit_reason_accepts_a_tracking_ref_at_the_live_tip(setup: Setup) -> None:
    reason = unique_commit_reason(
        setup.work,
        setup.tree,
        timeout=Timeout.GIT_WORKTREE,
        live_heads_fn=lambda _remote: {"main": setup.x},
    )
    assert reason is None


@pytest.fixture
def reflog_only(setup: Setup) -> Setup:
    """X is named only by the worktree's HEAD reflog and the stale tracking ref.

    The worktree's HEAD is back on the base, which the live default holds, so every
    route's own HEAD check passes and only the removal's record check can keep X.
    """
    git(setup.tree, "checkout", "-q", "--detach", setup.base)
    setup.rewind_origin()
    assert git(setup.work, "rev-parse", "refs/remotes/origin/main") == setup.x
    return setup


def test_the_shared_removal_keeps_a_commit_only_a_stale_tracking_ref_holds(
    reflog_only: Setup,
) -> None:
    """``branch_cleanup._remove_worktree``: the clean sweep, handover and idle-reaper removal."""
    from claude_code_hooks_daemon.core.branch_cleanup import _remove_worktree

    refusal = _remove_worktree(reflog_only.work, reflog_only.tree)
    assert refusal is not None
    assert reflog_only.x in refusal
    assert reflog_only.tree.exists()


def test_the_idle_reaper_keeps_a_commit_only_a_stale_tracking_ref_holds(
    reflog_only: Setup,
) -> None:
    from claude_code_hooks_daemon.config.models import BranchesConfig
    from claude_code_hooks_daemon.core.idle_agent_worktrees import _keep_reason

    reason = _keep_reason(
        reflog_only.work,
        BranchesConfig(),
        reflog_only.tree,
        None,
        reflog_only.base,
        (),
        lambda: {1: reflog_only.tmp_path / "elsewhere"},
        float(10**12),
    )
    assert reason is not None
    assert reflog_only.x in reason


def test_the_worktree_remove_hook_keeps_a_commit_only_a_stale_tracking_ref_holds(
    reflog_only: Setup,
) -> None:
    from claude_code_hooks_daemon.handlers.worktree_remove.worktree_remove_handler import (
        WorktreeRemoveHandler,
    )

    WorktreeRemoveHandler().handle(
        {"cwd": str(reflog_only.work), "worktree_path": str(reflog_only.tree)}
    )
    assert reflog_only.tree.exists()
    assert git(reflog_only.tree, "cat-file", "-t", reflog_only.x) == "commit"


def test_control_the_hook_removes_a_worktree_whose_reflog_the_live_default_holds(
    setup: Setup,
) -> None:
    from claude_code_hooks_daemon.handlers.worktree_remove.worktree_remove_handler import (
        WorktreeRemoveHandler,
    )

    git(setup.tree, "checkout", "-q", "--detach", setup.base)
    WorktreeRemoveHandler().handle({"cwd": str(setup.work), "worktree_path": str(setup.tree)})
    assert not setup.tree.exists()
