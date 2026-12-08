"""DestructiveGitHandler denies raw git writes in the plans meta worktree (Plan 00649, 2.2a)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest
from tests.support.git_fixtures import git_setup_timeout

from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import destructive_git
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=True,
        timeout=git_setup_timeout(),
    )


@pytest.fixture
def meta(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    root.mkdir()
    _git(root, "init", "--quiet", "-b", "main")
    _git(root, "config", "user.email", "raw@test.invalid")
    _git(root, "config", "user.name", "Raw")
    config = root / ".claude" / "hooks-daemon.yaml"
    config.parent.mkdir()
    config.write_text('version: "2.0"\nplan_workflow:\n  enabled: true\n  storage: hybrid\n')
    (root / ".gitignore").write_text("/untracked/\n")
    _git(root, "add", "-A")
    _git(root, "commit", "--quiet", "-m", "init")
    worktree = root / "untracked" / "plan-meta"
    _git(root, "worktree", "add", "--quiet", "-b", "plans", str(worktree))
    return worktree


def _input(command: str, cwd: Path) -> dict[str, Any]:
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}


class TestMetaWorktreeRawGit:
    def test_raw_commit_in_meta_worktree_is_denied(self, meta: Path) -> None:
        handler = DestructiveGitHandler()
        hook_input = _input("git commit -m plan", meta)
        assert handler.matches(hook_input) is True
        result = handler.handle(hook_input)
        assert result.decision == Decision.DENY
        assert result.rule == RuleID.GIT_META_WORKTREE_RAW
        assert "plans commit" in (result.reason or "")

    def test_same_command_in_main_checkout_is_not_ours(self, meta: Path) -> None:
        handler = DestructiveGitHandler()
        assert handler.matches(_input("git commit -m plan", meta.parent.parent)) is False

    def test_meta_lookup_runs_once_per_event(
        self, meta: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls: list[str] = []
        real = destructive_git.meta_worktree_raw_git_denial

        def counting(command: str, cwd: Path) -> str | None:
            calls.append(command)
            return real(command, cwd)

        monkeypatch.setattr(destructive_git, "meta_worktree_raw_git_denial", counting)
        handler = DestructiveGitHandler()
        hook_input = _input("git commit -m plan", meta)
        assert handler.matches(hook_input) is True
        assert handler.handle(hook_input).decision == Decision.DENY
        assert len(calls) == 1

    def test_rule_is_registered(self) -> None:
        ids = {rule.rule_id for rule in DestructiveGitHandler().get_rules()}
        assert RuleID.GIT_META_WORKTREE_RAW in ids
