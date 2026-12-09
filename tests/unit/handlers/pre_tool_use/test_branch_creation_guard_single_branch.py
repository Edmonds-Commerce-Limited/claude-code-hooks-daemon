"""branch_creation_guard in single-branch mode (Plan 00654 Task 2.2)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig, BranchMode, BranchWipConfig
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core.branch_records import (
    WORKTREE_CREATE_ROUTE,
    identity,
    write_creator,
)
from claude_code_hooks_daemon.core.hook_result import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.branch_creation_guard import (
    BranchCreationGuardHandler,
)

_LONG_AGO = 1_000.0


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


def _guard(repo: Path, mode: BranchMode) -> BranchCreationGuardHandler:
    guard = BranchCreationGuardHandler()
    guard._branches = BranchesConfig(
        mode=mode,
        default="main",
        ephemeral_ttl_hours=2,
        wip=BranchWipConfig(cap=5, mode="block", creation_grace=0),
    )
    guard._project_root_override = repo
    return guard


def _bash(command: str, cwd: Path) -> dict[str, Any]:
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}


def _isolated(cwd: Path) -> dict[str, Any]:
    return {
        "tool_name": "Agent",
        "tool_input": {"isolation": "worktree", "name": "helper", "prompt": "x"},
        "cwd": str(cwd),
    }


def _expired_ephemeral(repo: Path, name: str) -> None:
    tree = _git(repo, "rev-parse", "main^{tree}").strip()
    tip = _git(repo, "commit-tree", tree, "-p", "main", "-m", "unlanded").strip()
    _git(repo, "update-ref", f"refs/heads/{name}", tip)
    write_creator(repo, name, identity("s", None), WORKTREE_CREATE_ROUTE, now=_LONG_AGO)


_CREATIONS = [
    "git branch fresh",
    "git switch -c fresh",
    "git checkout -b fresh",
    "git worktree add -b fresh ../wt",
]


class TestSingleBranchMode:
    @pytest.mark.parametrize("command", _CREATIONS)
    def test_every_named_creation_route_is_denied(self, repo: Path, command: str) -> None:
        result = _guard(repo, "single-branch").handle(_bash(command, repo))
        assert result.decision == Decision.DENY
        assert result.reason is not None
        assert result.reason.startswith(f"BLOCKED [{RuleID.BRANCH_SINGLE_BRANCH_MODE}]")
        assert "fresh" in result.reason

    def test_an_existing_branch_is_no_creation(self, repo: Path) -> None:
        _git(repo, "branch", "existing")
        result = _guard(repo, "single-branch").handle(_bash("git branch existing", repo))
        assert result.decision == Decision.ALLOW

    def test_isolated_dispatch_is_allowed(self, repo: Path) -> None:
        result = _guard(repo, "single-branch").handle(_isolated(repo))
        assert result.decision == Decision.ALLOW

    def test_isolated_dispatch_skips_the_pool_caps(self, repo: Path) -> None:
        for name in ("a", "b", "c", "d", "e", "f"):
            tree = _git(repo, "rev-parse", "main^{tree}").strip()
            tip = _git(repo, "commit-tree", tree, "-p", "main", "-m", name).strip()
            _git(repo, "update-ref", f"refs/heads/{name}", tip)
        result = _guard(repo, "single-branch").handle(_isolated(repo))
        assert result.decision == Decision.ALLOW

    def test_isolated_dispatch_is_denied_while_an_expired_branch_is_unlanded(
        self, repo: Path
    ) -> None:
        _expired_ephemeral(repo, "agent-old")
        result = _guard(repo, "single-branch").handle(_isolated(repo))
        assert result.decision == Decision.DENY
        assert result.reason is not None
        assert result.reason.startswith(f"BLOCKED [{RuleID.BRANCH_EPHEMERAL_EXPIRED}]")
        assert "agent-old" in result.reason

    def test_a_landed_old_ephemeral_branch_does_not_block(self, repo: Path) -> None:
        _git(repo, "branch", "agent-done")
        write_creator(repo, "agent-done", identity("s", None), WORKTREE_CREATE_ROUTE, now=_LONG_AGO)
        result = _guard(repo, "single-branch").handle(_isolated(repo))
        assert result.decision == Decision.ALLOW


class TestFeatureBranchModeUnchanged:
    @pytest.mark.parametrize("command", _CREATIONS)
    def test_named_creation_under_the_cap_is_allowed(self, repo: Path, command: str) -> None:
        result = _guard(repo, "feature-branch").handle(_bash(command, repo))
        assert result.decision == Decision.ALLOW

    def test_an_expired_ephemeral_record_does_not_block_a_dispatch(self, repo: Path) -> None:
        _expired_ephemeral(repo, "agent-old")
        result = _guard(repo, "feature-branch").handle(_isolated(repo))
        assert result.decision == Decision.ALLOW


class TestRules:
    def test_both_single_branch_rules_are_declared(self) -> None:
        ids = {rule.rule_id for rule in BranchCreationGuardHandler().get_rules()}
        assert RuleID.BRANCH_SINGLE_BRANCH_MODE in ids
        assert RuleID.BRANCH_EPHEMERAL_EXPIRED in ids

    def test_the_single_branch_fix_says_commit_on_the_default_branch(self) -> None:
        rule = next(
            rule
            for rule in BranchCreationGuardHandler().get_rules()
            if rule.rule_id == RuleID.BRANCH_SINGLE_BRANCH_MODE
        )
        assert "commit on the default branch" in rule.fix.lower()
