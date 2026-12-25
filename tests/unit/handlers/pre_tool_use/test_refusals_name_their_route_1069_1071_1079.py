"""A refusal names the condition and the command that go on from it (GitHub #1069, #1071, #1079)."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_destructive_git_checkout_side import _git
from tests.unit.handlers.pre_tool_use.test_destructive_git_checkout_side import repo as repo

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)


def _refusal(guard: object, command: str, cwd: Path) -> str:
    assert isinstance(guard, DestructiveGitHandler | SecretFileGuardHandler)
    event = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}
    assert guard.matches(event)
    result = guard.handle(event)
    assert result.decision is Decision.DENY
    return result.reason or ""


@pytest.mark.parametrize("side", ["--ours", "--theirs"])
def test_a_side_checkout_over_hand_edits_names_how_to_read_a_side(repo: Path, side: str) -> None:
    _git(repo, "merge", "other", check=False)
    (repo / "plan.md").write_text((repo / "plan.md").read_text() + "mine\n")
    said = _refusal(DestructiveGitHandler(), f"git checkout {side} -- plan.md", repo)
    assert "edited by hand" in said
    assert "exactly the conflict text git wrote" in said
    for route in ("git show :2:<path>", "git show :3:<path>", "git checkout -m -- <path>"):
        assert route in said
    assert "git checkout <commit> -- <paths>" not in said


def test_a_plain_path_checkout_keeps_its_own_text(repo: Path) -> None:
    (repo / "keep.md").write_text("mine\n")
    said = _refusal(DestructiveGitHandler(), "git checkout -- keep.md", repo)
    assert "git checkout <commit> -- <paths>" in said
    assert "git show :2:<path>" not in said


def test_removing_a_worktree_with_an_unheld_commit_names_the_reaper(
    repo: Path, tmp_path: Path
) -> None:
    lane = tmp_path / "lane"
    _git(repo, "worktree", "add", "-q", "--detach", str(lane))
    (lane / "only-here.md").write_text("work\n")
    _git(lane, "add", "only-here.md")
    _git(lane, "commit", "-q", "-m", "only here")
    said = _refusal(DestructiveGitHandler(), f"git worktree remove --force {lane}", repo)
    assert "when a no-value vote covers it, run" in said
    assert "worktree-reap --reap --whole --only lane" in said
    assert "links into the main checkout" in said


def test_a_protected_name_says_that_the_metadata_command_stands_alone(tmp_path: Path) -> None:
    name = "x." + "sec" + "ret"
    (tmp_path / name).write_text("fake\n")
    guard = SecretFileGuardHandler()
    alone = f"bin/hooks-daemon secret-meta {name}"
    event = {"tool_name": "Bash", "tool_input": {"command": alone}, "cwd": str(tmp_path)}
    assert not guard.matches(event)
    said = _refusal(guard, f"timeout 9 {alone} | cat", tmp_path)
    assert "a command of its own" in said
