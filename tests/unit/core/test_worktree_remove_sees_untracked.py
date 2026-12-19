"""An automatic ``git worktree remove`` refuses an untracked file whatever the repo config says.

Plain ``git worktree remove`` obeys ``status.showUntrackedFiles=no`` and then deletes the
untracked files instead of refusing, so the no-force backstop needs the explicit setting.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.branch_cleanup import _remove_worktree
from claude_code_hooks_daemon.utils.git_repo import run_git, worktree_remove_argv

_ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
}


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, env=_ENV, check=True, capture_output=True)


@pytest.fixture
def tree(tmp_path: Path) -> tuple[Path, Path]:
    """A repo hiding untracked files by config, and a linked worktree holding one."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    (repo / "a.txt").write_text("a")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-m", "base")
    _git(repo, "config", "status.showUntrackedFiles", "no")
    path = tmp_path / "wt"
    _git(repo, "worktree", "add", "-b", "work", str(path))
    (path / "precious.txt").write_text("unsaved work")
    return repo, path


def test_argv_carries_the_setting_before_the_subcommand() -> None:
    argv = worktree_remove_argv("/x")
    assert argv[:2] == ("-c", "status.showUntrackedFiles=all")
    assert argv[2:] == ("worktree", "remove", "/x")
    assert "--force" in worktree_remove_argv("/x", force=True)


def test_argv_refuses_untracked_file_under_hiding_config(tree: tuple[Path, Path]) -> None:
    repo, path = tree
    result = run_git(repo, *worktree_remove_argv(path))
    assert result.returncode != 0
    assert (path / "precious.txt").read_text() == "unsaved work"


def test_cleanup_removal_keeps_untracked_file_when_the_gate_wrongly_says_remove(
    tree: tuple[Path, Path],
) -> None:
    repo, path = tree
    refusal = _remove_worktree(repo, path)
    assert refusal is not None
    assert (path / "precious.txt").read_text() == "unsaved work"
