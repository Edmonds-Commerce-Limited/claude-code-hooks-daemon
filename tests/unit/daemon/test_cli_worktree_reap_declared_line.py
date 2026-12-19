"""A reap honours a declared integration line the way `delete-branch` does (owner ruling Q33).

A branch merged by a merge commit into a pushed ``release/*`` line that the repository
declares under ``branches.integration_lines`` is finished work, even though the default
does not contain it. The reap's landed proof must say so; an undeclared line, a line the
remote has moved past this clone's copy of, and a dirty worktree all keep the worktree.
"""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.worktree_reaping import landed_proof_fn
from claude_code_hooks_daemon.daemon.cli import cmd_worktree_reap

pytestmark = pytest.mark.usefixtures("default_branch_is_main")

_NAME = "agent-line-1"
_LINE = "release/9.9"
_DECLARED = BranchesConfig(integration_lines=["release/*"])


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


def _declare_lines(root: Path) -> None:
    """Write the project config the reap reads, declaring ``release/*`` an integration line."""
    config = root / ".claude" / "hooks-daemon.yaml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text('branches:\n  integration_lines: ["release/*"]\n', encoding="utf-8")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A clone whose worktree branch is merged into a pushed ``release/9.9``, not into main."""
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    root = tmp_path / "repo"
    _git(tmp_path, "clone", "-q", str(remote), str(root))
    (root / ".gitignore").write_text(".claude/worktrees/\n.claude/hooks-daemon.yaml\n")
    _git(root, "add", ".gitignore")
    _git(root, "commit", "-q", "-m", "root")
    _git(root, "push", "-q", "-u", "origin", "main")
    _git(root, "remote", "set-head", "origin", "main")
    _declare_lines(root)
    tree = root / ".claude" / "worktrees" / _NAME
    _git(root, "worktree", "add", "-q", "-b", _NAME, str(tree))
    (tree / "work.txt").write_text("work\n", encoding="utf-8")
    _git(tree, "add", "work.txt")
    _git(tree, "commit", "-q", "-m", "work")
    _git(root, "checkout", "-q", "-b", _LINE, "main")
    _git(root, "merge", "-q", "--no-ff", "-m", "merge the work", _NAME)
    _git(root, "push", "-q", "origin", _LINE)
    return root


def _reap(repo: Path) -> int:
    args = argparse.Namespace(
        project_root=str(repo), base_branch="main", reap=True, only=None, reap_branches=True
    )
    return cmd_worktree_reap(
        args, age_fn=lambda _p: 999_999.0, process_cwds_fn=lambda: {1: Path("/elsewhere")}
    )


def _kept(repo: Path) -> bool:
    return (repo / ".claude" / "worktrees" / _NAME).exists()


def test_a_tip_merged_into_a_pushed_declared_line_is_landed(repo: Path) -> None:
    proof = landed_proof_fn(repo, ("refs/remotes/origin/main", "main"), config=_DECLARED)(_NAME)
    assert proof is not None
    assert proof.tip == _git(repo, "rev-parse", _NAME)


def test_reap_removes_a_worktree_merged_into_a_pushed_declared_line(repo: Path) -> None:
    _reap(repo)
    assert not _kept(repo)
    assert _git(repo, "branch", "--list", _NAME) == ""


def test_reap_keeps_a_worktree_merged_only_into_an_undeclared_line(repo: Path) -> None:
    (repo / ".claude" / "hooks-daemon.yaml").write_text("branches: {}\n", encoding="utf-8")
    _reap(repo)
    assert _kept(repo)
    assert _git(repo, "branch", "--list", _NAME) != ""


def test_reap_keeps_a_worktree_when_the_declared_line_moved_on_the_remote(repo: Path) -> None:
    other = repo.parent / "other"
    _git(repo.parent, "clone", "-q", str(repo.parent / "remote.git"), str(other))
    _git(other, "config", "user.email", "t@example.com")
    _git(other, "config", "user.name", "t")
    _git(other, "checkout", "-q", "-B", _LINE, "origin/main")
    _git(other, "commit", "-q", "--allow-empty", "-m", "rewritten")
    _git(other, "push", "-q", "--force", "origin", _LINE)
    _reap(repo)
    assert _kept(repo)


def test_reap_keeps_a_worktree_when_the_declared_line_is_not_pushed(repo: Path) -> None:
    _git(repo, "push", "-q", "origin", "--delete", _LINE)
    _reap(repo)
    assert _kept(repo)


def test_reap_keeps_a_dirty_worktree_merged_into_a_pushed_declared_line(repo: Path) -> None:
    tree = repo / ".claude" / "worktrees" / _NAME
    (tree / "scratch.txt").write_text("uncommitted\n", encoding="utf-8")
    _reap(repo)
    assert _kept(repo)
    assert (tree / "scratch.txt").exists()
