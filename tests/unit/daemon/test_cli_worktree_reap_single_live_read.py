"""One ``worktree-reap`` run reads the remote once, however many branches it judges."""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core import (
    branch_cleanup,
    branch_delete_decision,
    remote_branch_proof,
    worktree_reaping,
)
from claude_code_hooks_daemon.daemon.cli import cmd_worktree_reap
from claude_code_hooks_daemon.utils import remote_refs
from claude_code_hooks_daemon.utils.git_repo import run_git as real_run_git

pytestmark = pytest.mark.usefixtures("default_branch_is_main")

_BRANCHES = ("agent-one", "agent-two", "agent-three")


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    )
    return result.stdout


def _commit(repo: Path, filename: str) -> None:
    (repo / filename).write_text(f"{filename}\n", encoding="utf-8")
    _git(repo, "add", filename)
    _git(repo, "commit", "-m", f"add {filename}")


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Test Author")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "test@example.com")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Test Author")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test@example.com")
    monkeypatch.setenv("HOME", str(tmp_path))


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """``main`` plus three ``agent-*`` branches, each merged into it and pushed."""
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--quiet", "--bare", str(bare)], check=True)
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-b", "main")
    _commit(path, "base.txt")
    _git(path, "remote", "add", "origin", str(bare))
    for name in _BRANCHES:
        _git(path, "checkout", "-b", name, "main")
        _commit(path, f"{name}.txt")
        _git(path, "push", "--quiet", "origin", name)
        _git(path, "checkout", "main")
        _git(path, "merge", "--no-ff", "-m", f"Merge {name}", name)
    _git(path, "push", "--quiet", "origin", "main")
    return path


@pytest.fixture
def ls_remote_calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
    """Every ``git ls-remote`` any module of the proof makes."""
    calls: list[tuple[str, ...]] = []

    def counting(directory: Path, *args: str, **kwargs: Any) -> Any:
        if "ls-remote" in args:
            calls.append(tuple(args))
        return real_run_git(directory, *args, **kwargs)

    for module in (
        branch_delete_decision,
        remote_branch_proof,
        remote_refs,
        branch_cleanup,
        worktree_reaping,
    ):
        if hasattr(module, "run_git"):
            monkeypatch.setattr(module, "run_git", counting)
    return calls


def test_a_run_over_three_branches_makes_one_ls_remote(
    repo: Path, ls_remote_calls: list[tuple[str, ...]]
) -> None:
    args = argparse.Namespace(
        project_root=str(repo),
        base_branch="main",
        reap=False,
        only=None,
        reap_branches=True,
    )
    cmd_worktree_reap(args)
    assert len(ls_remote_calls) == 1
