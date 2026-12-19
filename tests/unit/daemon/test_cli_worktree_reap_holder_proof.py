"""A reap accepts one proof only: the base holds the branch. Another ref holding it is no proof.

The tip sits under ``refs/archive/*`` (or under a child branch) on the remote, never in
the base. Held by another ref is not merged, so the worktree and its branch stay.
"""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

import pytest
from tests.support.commit_refusal import assert_commits_refused

from claude_code_hooks_daemon.core.worktree_reaping import LandedProof, landed_proof_fn
from claude_code_hooks_daemon.daemon.cli import cmd_worktree_reap

pytestmark = pytest.mark.usefixtures("default_branch_is_main")

_NAME = "agent-held-1"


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
    """A clone with a worktree whose one commit is pushed only as ``refs/archive/held``."""
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    root = tmp_path / "repo"
    _git(tmp_path, "clone", "-q", str(remote), str(root))
    (root / ".gitignore").write_text(".claude/worktrees/\n", encoding="utf-8")
    _git(root, "add", ".gitignore")
    _git(root, "commit", "-q", "-m", "root")
    _git(root, "push", "-q", "-u", "origin", "main")
    _git(root, "remote", "set-head", "origin", "main")
    tree = root / ".claude" / "worktrees" / _NAME
    _git(root, "worktree", "add", "-q", "-b", _NAME, str(tree))
    (tree / "work.txt").write_text("work\n", encoding="utf-8")
    _git(tree, "add", "work.txt")
    _git(tree, "commit", "-q", "-m", "work")
    _git(root, "push", "-q", "origin", f"{_NAME}:refs/archive/held")
    return root


def _reap(repo: Path) -> int:
    args = argparse.Namespace(
        project_root=str(repo), base_branch="main", reap=True, only=None, reap_branches=True
    )
    return cmd_worktree_reap(
        args, age_fn=lambda _p: 999_999.0, process_cwds_fn=lambda: {1: Path("/elsewhere")}
    )


def test_a_tip_held_only_by_another_remote_ref_is_not_landed(repo: Path) -> None:
    assert_commits_refused(landed_proof_fn(repo, ("main",))(_NAME))


def test_a_tip_merged_into_a_base_only_this_clone_holds_is_not_landed(repo: Path) -> None:
    _git(repo, "merge", "-q", "--no-ff", "-m", "merge", _NAME)
    assert_commits_refused(landed_proof_fn(repo, ("main",))(_NAME))


def test_a_tip_merged_into_the_pushed_base_is_landed(repo: Path) -> None:
    _git(repo, "merge", "-q", "--no-ff", "-m", "merge", _NAME)
    _git(repo, "push", "-q", "origin", "main")
    proof = landed_proof_fn(repo, ("main",))(_NAME)
    assert isinstance(proof, LandedProof)
    assert proof.tip == _git(repo, "rev-parse", _NAME)


def test_the_proof_needs_a_target(repo: Path) -> None:
    with pytest.raises(ValueError, match="at least one target"):
        landed_proof_fn(repo, ())


def test_reap_keeps_a_worktree_held_only_by_another_remote_ref(repo: Path) -> None:
    _reap(repo)
    assert (repo / ".claude" / "worktrees" / _NAME).exists()
    assert _git(repo, "branch", "--list", _NAME) != ""


def test_reap_keeps_a_worktree_held_only_by_a_child_branch(repo: Path) -> None:
    _git(repo, "push", "-q", "origin", "--delete", "refs/archive/held")
    child = repo.parent / "child"
    _git(repo, "worktree", "add", "-q", "-b", "child", str(child), _NAME)
    (child / "more.txt").write_text("more\n", encoding="utf-8")
    _git(child, "add", "more.txt")
    _git(child, "commit", "-q", "-m", "more")
    _git(repo, "push", "-q", "origin", "child")
    _reap(repo)
    assert (repo / ".claude" / "worktrees" / _NAME).exists()
    assert _git(repo, "branch", "--list", _NAME) != ""
