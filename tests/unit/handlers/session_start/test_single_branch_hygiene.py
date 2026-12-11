"""Session-start hygiene in ``branches.mode: single-branch`` (Plan 00654 Task 3.2).

- ``ladder_notice`` (every pool advisor, the sweep and the stop gate) is silent:
  there are no pools in this mode.
- ``single_branch_lines`` names every non-default branch as a violation, and an
  ephemeral sub-agent branch only once it is past its TTL and unlanded.
- ``git_upstream_checker`` defaults to ``auto-pull`` unless ``mode`` is set.
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig, BranchWipConfig
from claude_code_hooks_daemon.core.branch_ladder import ladder_notice
from claude_code_hooks_daemon.core.branch_records import WORKTREE_CREATE_ROUTE, write_creator
from claude_code_hooks_daemon.core.branch_sweep import single_branch_lines
from claude_code_hooks_daemon.handlers.session_start.git_upstream_checker import (
    GitUpstreamCheckerHandler,
)

HOUR = 3600
SINGLE = BranchesConfig.model_validate(
    {"mode": "single-branch", "default": "main", "wip": {"cap": 1}}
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
    (root / ".git" / "info" / "exclude").write_text("untracked/\n")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    return root


def _with_commit(repo: Path, name: str) -> None:
    _git(repo, "branch", name, "main")
    tree = _git(repo, "rev-parse", f"{name}^{{tree}}").strip()
    sha = _git(repo, "commit-tree", tree, "-p", name, "-m", f"work on {name}").strip()
    _git(repo, "update-ref", f"refs/heads/{name}", sha)


def _ephemeral(repo: Path, name: str, *, age_hours: float) -> None:
    _with_commit(repo, name)
    write_creator(repo, name, "s:", WORKTREE_CREATE_ROUTE, now=time.time() - age_hours * HOUR)


class TestLadderIsSilent:
    def test_an_over_cap_pool_says_nothing_in_single_branch_mode(self, repo: Path) -> None:
        for name in ("a", "b", "c"):
            _with_commit(repo, name)
        assert ladder_notice(repo, SINGLE, session_id=None, throttle=None) == []

    def test_the_same_pool_is_reported_in_feature_branch_mode(self, repo: Path) -> None:
        for name in ("a", "b", "c"):
            _with_commit(repo, name)
        feature = BranchesConfig(default="main", wip=BranchWipConfig(cap=1))
        assert ladder_notice(repo, feature, session_id=None, throttle=None) != []


class TestSingleBranchLines:
    def test_a_clean_repository_has_none(self, repo: Path) -> None:
        assert single_branch_lines(repo, SINGLE) == []

    def test_a_named_branch_is_a_violation(self, repo: Path) -> None:
        _with_commit(repo, "feat")
        lines = "\n".join(single_branch_lines(repo, SINGLE))
        assert "feat" in lines
        assert "single-branch" in lines

    def test_an_ephemeral_branch_inside_its_ttl_is_not_reported(self, repo: Path) -> None:
        _ephemeral(repo, "agent-x", age_hours=2)
        assert single_branch_lines(repo, SINGLE) == []

    def test_an_overdue_ephemeral_branch_is_reported_with_the_landing_fix(
        self, repo: Path
    ) -> None:
        _ephemeral(repo, "agent-x", age_hours=30)
        lines = "\n".join(single_branch_lines(repo, SINGLE))
        assert "agent-x" in lines
        assert "merge" in lines

    def test_feature_branch_mode_has_no_such_lines(self, repo: Path) -> None:
        _with_commit(repo, "feat")
        assert single_branch_lines(repo, BranchesConfig(default="main")) == []


class TestUpstreamCheckerDefault:
    def test_single_branch_defaults_to_auto_pull(self) -> None:
        handler = GitUpstreamCheckerHandler()
        handler._branches = SINGLE
        assert handler._resolve_mode() == "auto-pull"

    def test_an_explicit_mode_wins_in_single_branch(self) -> None:
        handler = GitUpstreamCheckerHandler()
        handler._branches = SINGLE
        handler._mode = "warn"
        assert handler._resolve_mode() == "warn"

    def test_feature_branch_default_is_still_warn(self) -> None:
        assert GitUpstreamCheckerHandler()._resolve_mode() == "warn"
