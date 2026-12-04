"""Command reading of the worktree side guard (Plan 00646 Task 1.3).

The handler-level behaviour with real repositories is in
tests/unit/handlers/pre_tool_use/test_destructive_git_worktree_side.py.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.worktree_side_guard import (
    names_worktree_prune_or_remove,
    worktree_side_denial,
)


@pytest.mark.parametrize(
    ("command", "named"),
    [
        ("git worktree prune", True),
        ("git -C /r worktree remove --force /r/wt", True),
        ("cd /r && git worktree prune -v", True),
        ("git worktree list", False),
        ("git worktree add ../x", False),
        ("echo 'git worktree prune'", False),
        ("git status", False),
    ],
)
def test_names_worktree_prune_or_remove(command: str, named: bool) -> None:
    assert names_worktree_prune_or_remove(command) is named


@pytest.mark.parametrize("flag", ["-n", "--dry-run", "-nv"])
def test_a_dry_run_is_not_judged(tmp_path: Path, flag: str) -> None:
    assert (
        worktree_side_denial(f"git -C {tmp_path / 'not-a-repo'} worktree prune {flag}", tmp_path)
        is None
    )


@pytest.mark.parametrize("flags", ["--expire=n", "-v", "--verbose", "--expire 1.day"])
def test_flags_that_are_not_a_dry_run_are_judged(tmp_path: Path, flags: str) -> None:
    denial = worktree_side_denial(f"git -C {tmp_path / 'nope'} worktree prune {flags}", tmp_path)
    assert denial is not None


def test_a_command_without_either_is_not_judged(tmp_path: Path) -> None:
    assert worktree_side_denial("git status", tmp_path) is None


def test_an_unclassifiable_repository_is_denied(tmp_path: Path) -> None:
    denial = worktree_side_denial(f"git -C {tmp_path / 'nope'} worktree prune", tmp_path)
    assert denial is not None
    assert "could not be verified" in denial
