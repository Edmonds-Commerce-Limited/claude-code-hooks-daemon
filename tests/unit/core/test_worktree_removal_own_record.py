"""The shared worktree removals keep a commit only the worktree's own refs hold (Plan 00665).

Real git, both ref backends: a removal deletes the worktree's HEAD, reflog and
per-worktree refs, so a commit only they name must keep the worktree.
"""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.branch_cleanup import _remove_worktree
from claude_code_hooks_daemon.core.worktree_reaping import (
    MINIMUM_AGE_SECONDS,
    WorktreeState,
    reap_worktree,
)


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture(params=["files", "reftable"])
def repo(request: pytest.FixtureRequest, tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    _git(tmp_path, "init", "-q", "-b", "main", f"--ref-format={request.param}", str(root))
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _git(root, "config", "commit.gpgsign", "false")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    return root


def _tree(repo: Path) -> Path:
    tree = repo.parent / "agent-tree"
    _git(repo, "worktree", "add", "-q", "--detach", str(tree), "main")
    return tree


def _unique(tree: Path, ref: str = "refs/worktree/keep") -> str:
    sha = _git(tree, "commit-tree", "-p", "main", "-m", "work", "main^{tree}")
    _git(tree, "update-ref", ref, sha)
    return sha


def _state(tree: Path) -> WorktreeState:
    return WorktreeState(
        name=tree.name,
        path=tree,
        branch=None,
        uncommitted_paths=(),
        commits_ahead_of_base=0,
        unlanded_patches=0,
        live_process_pids=(),
        age_seconds=MINIMUM_AGE_SECONDS + 1,
    )


def _no_blockers(_path: Path) -> Sequence[str]:
    return ()


class TestReapWorktree:
    def test_a_per_worktree_ref_commit_keeps_the_worktree(self, repo: Path) -> None:
        tree = _tree(repo)
        sha = _unique(tree)
        outcome = reap_worktree(repo, _state(tree), blockers_fn=_no_blockers)
        assert not outcome.removed
        assert outcome.blocked
        assert tree.exists()
        assert _git(tree, "rev-parse", "--verify", "refs/worktree/keep") == sha

    def test_a_worktree_with_nothing_unique_is_removed(self, repo: Path) -> None:
        tree = _tree(repo)
        outcome = reap_worktree(repo, _state(tree), blockers_fn=_no_blockers)
        assert outcome.removed
        assert not tree.exists()


class TestRemoveWorktree:
    def test_a_per_worktree_ref_commit_keeps_the_worktree(self, repo: Path) -> None:
        tree = _tree(repo)
        sha = _unique(tree, "refs/bisect/bad")
        refusal = _remove_worktree(repo, tree)
        assert refusal is not None
        assert tree.exists()
        assert _git(tree, "rev-parse", "--verify", "refs/bisect/bad") == sha

    def test_a_commit_held_by_a_branch_does_not_keep_it(self, repo: Path) -> None:
        tree = _tree(repo)
        sha = _unique(tree)
        _git(repo, "branch", "saved", sha)
        assert _remove_worktree(repo, tree) is None
        assert not tree.exists()

    def test_a_worktree_with_nothing_unique_is_removed(self, repo: Path) -> None:
        tree = _tree(repo)
        assert _remove_worktree(repo, tree) is None
        assert not tree.exists()
