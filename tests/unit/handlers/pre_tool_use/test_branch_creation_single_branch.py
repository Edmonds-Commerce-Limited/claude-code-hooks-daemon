"""``branch_creation_guard`` in ``branches.mode: single-branch`` (Plan 00654 Task 2.2).

Every named branch creation is refused under ``R-BRANCH-SINGLE-BRANCH-MODE``,
whatever the pools hold; an ``isolation: worktree`` Agent dispatch is allowed,
because the branch WorktreeCreate makes for it is ephemeral and lands on the
default branch. Feature-branch mode is unchanged.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any, Literal

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig, BranchWipConfig
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core.hook_result import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.branch_creation_guard import (
    BranchCreationGuardHandler,
)


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    return root


def _guard(
    repo: Path, mode: Literal["feature-branch", "single-branch"]
) -> BranchCreationGuardHandler:
    guard = BranchCreationGuardHandler()
    guard._branches = BranchesConfig(
        mode=mode, default="main", wip=BranchWipConfig(cap=10, mode="block")
    )
    guard._project_root_override = repo
    return guard


def _bash(command: str, cwd: Path) -> dict[str, Any]:
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}


def _agent(cwd: Path, **tool_input: Any) -> dict[str, Any]:
    return {"tool_name": "Agent", "tool_input": tool_input, "cwd": str(cwd)}


CREATIONS = [
    "git switch -c feat",
    "git switch --create feat",
    "git checkout -b feat",
    "git branch feat",
    "git worktree add -b feat ../wt",
    "git worktree add ../feat",
]


class TestSingleBranchMode:
    @pytest.mark.parametrize("command", CREATIONS)
    def test_every_named_creation_is_denied(self, repo: Path, command: str) -> None:
        guard = _guard(repo, "single-branch")
        hook_input = _bash(command, repo)
        assert guard.matches(hook_input)
        result = guard.handle(hook_input)
        assert result.decision == Decision.DENY
        assert result.reason is not None
        assert RuleID.BRANCH_SINGLE_BRANCH_MODE in result.reason
        assert "`feat`" in result.reason
        # The chain appends the rule's fix; a second copy here printed it twice.
        assert "Fix:" not in result.reason

    def test_a_branch_in_another_repository_is_not_judged(self, repo: Path, tmp_path: Path) -> None:
        other = tmp_path / "other"
        other.mkdir()
        _git(other, "init", "-q", "-b", "main")
        result = _guard(repo, "single-branch").handle(
            _bash(f"git -C {other} checkout -b feat", repo)
        )
        assert result.decision == Decision.ALLOW

    @pytest.mark.parametrize("name", ["plans/meta", "develop"])
    def test_a_reserved_name_is_judged_like_any_other(self, repo: Path, name: str) -> None:
        guard = _guard(repo, "single-branch")
        guard._branches = guard._branches.model_copy(update={"exempt": ["plans/*"]})
        result = guard.handle(_bash(f"git branch {name}", repo))
        assert result.decision == Decision.DENY

    def test_the_default_branch_is_not_refused(self, repo: Path) -> None:
        _git(repo, "checkout", "-q", "--detach")
        _git(repo, "branch", "-D", "main")
        result = _guard(repo, "single-branch").handle(_bash("git branch main", repo))
        assert result.decision == Decision.ALLOW

    def test_resetting_an_existing_branch_is_not_a_creation(self, repo: Path) -> None:
        _git(repo, "branch", "old")
        result = _guard(repo, "single-branch").handle(_bash("git branch -f old main", repo))
        assert result.decision == Decision.ALLOW

    def test_one_refused_name_among_allowed_ones_denies(self, repo: Path) -> None:
        _git(repo, "branch", "old")
        result = _guard(repo, "single-branch").handle(
            _bash("git branch -f old main && git switch -c feat", repo)
        )
        assert result.decision == Decision.DENY
        assert result.reason is not None
        assert "`feat`" in result.reason
        assert "`old`" not in result.reason

    def test_an_isolated_dispatch_is_allowed(self, repo: Path) -> None:
        guard = _guard(repo, "single-branch")
        hook_input = _agent(repo, isolation="worktree", prompt="x")
        result = guard.handle(hook_input)
        assert result.decision == Decision.ALLOW

    def test_a_plain_switch_to_the_default_is_not_a_creation(self, repo: Path) -> None:
        guard = _guard(repo, "single-branch")
        assert not guard.matches(_bash("git switch main", repo))

    def test_the_rule_is_listed(self, repo: Path) -> None:
        ids = {rule.rule_id for rule in _guard(repo, "single-branch").get_rules()}
        assert RuleID.BRANCH_SINGLE_BRANCH_MODE in ids


class TestFeatureBranchModeUnchanged:
    @pytest.mark.parametrize("command", CREATIONS)
    def test_a_creation_under_the_cap_is_allowed(self, repo: Path, command: str) -> None:
        result = _guard(repo, "feature-branch").handle(_bash(command, repo))
        assert result.decision == Decision.ALLOW
