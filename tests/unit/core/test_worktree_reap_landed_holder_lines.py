"""The branch delete after a reap is bounded by the proof the reap judged (Q33).

A worktree is reaped on a landed proof of tier ``holder`` made while it was checked out,
so only a pushed, declared integration line could be that holder. Once the worktree is
gone the branch delete must ask the same question of the same remote reading: an
ordinary remote branch holding the tip, or a tip that has moved, keeps the branch.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.worktree_reaping import (
    MINIMUM_AGE_SECONDS,
    LandedProof,
    LiveReads,
    ReapOutcome,
    WorktreeState,
    reap_worktree,
)

_NAME = "agent-held-2"
_TARGETS = ("refs/remotes/origin/main", "main")


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture(autouse=True)
def _identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for key, value in (("NAME", "T"), ("EMAIL", "t@example.com")):
        monkeypatch.setenv(f"GIT_AUTHOR_{key}", value)
        monkeypatch.setenv(f"GIT_COMMITTER_{key}", value)
    monkeypatch.setenv("HOME", str(tmp_path))


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A clone declaring ``release/*``, with a worktree whose one commit is not on main."""
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    root = tmp_path / "repo"
    _git(tmp_path, "clone", "-q", str(remote), str(root))
    (root / ".gitignore").write_text(".claude/worktrees/\n.claude/hooks-daemon.yaml\n")
    _git(root, "add", ".gitignore")
    _git(root, "commit", "-q", "-m", "root")
    _git(root, "push", "-q", "-u", "origin", "main")
    _git(root, "remote", "set-head", "origin", "main")
    config = root / ".claude" / "hooks-daemon.yaml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text('branches:\n  integration_lines: ["release/*"]\n', encoding="utf-8")
    tree = root / ".claude" / "worktrees" / _NAME
    _git(root, "worktree", "add", "-q", "-b", _NAME, str(tree))
    (tree / "work.txt").write_text("work\n", encoding="utf-8")
    _git(tree, "add", "work.txt")
    _git(tree, "commit", "-q", "-m", "work")
    return root


def _reap(repo: Path, tip: str | None = None) -> ReapOutcome:
    path = repo / ".claude" / "worktrees" / _NAME
    head = tip or _git(path, "rev-parse", "HEAD")
    state = WorktreeState(
        name=_NAME,
        path=path,
        branch=_NAME,
        uncommitted_paths=(),
        commits_ahead_of_base=1,
        unlanded_patches=1,
        live_process_pids=(),
        age_seconds=MINIMUM_AGE_SECONDS + 1,
        tip=head,
        reflog_unheld="",
        landed=LandedProof(tier="holder", detail="held", tip=head, targets=_TARGETS),
    )
    return reap_worktree(repo, state, blockers_fn=lambda _p: (), live_heads_fn=LiveReads(repo))


def test_a_declared_line_holding_the_tip_deletes_the_branch(repo: Path) -> None:
    _git(repo, "push", "-q", "origin", f"{_NAME}:refs/heads/release/9.9")
    _git(repo, "fetch", "-q", "origin")
    outcome = _reap(repo)
    assert outcome.branch_removed, outcome.detail
    assert _git(repo, "branch", "--list", _NAME) == ""


def test_a_branch_tip_that_moved_after_the_proof_keeps_the_branch(repo: Path) -> None:
    proved = _git(repo / ".claude" / "worktrees" / _NAME, "rev-parse", "HEAD")
    tree = repo / ".claude" / "worktrees" / _NAME
    (tree / "later.txt").write_text("later\n", encoding="utf-8")
    _git(tree, "add", "later.txt")
    _git(tree, "commit", "-q", "-m", "later")
    _git(repo, "push", "-q", "origin", f"{_NAME}:refs/heads/release/9.9")
    _git(repo, "fetch", "-q", "origin")
    outcome = _reap(repo, tip=proved)
    assert outcome.removed
    assert not outcome.branch_removed
    assert _git(repo, "branch", "--list", _NAME) != ""


def test_an_ordinary_remote_branch_holding_the_tip_keeps_the_branch(repo: Path) -> None:
    _git(repo, "push", "-q", "origin", f"{_NAME}:refs/heads/feat-holder")
    _git(repo, "fetch", "-q", "origin")
    outcome = _reap(repo)
    assert outcome.removed
    assert not outcome.branch_removed
    assert _git(repo, "branch", "--list", _NAME) != ""
