"""Ephemeral sub-agent branches in single-branch mode (Plan 00654 Tasks 1.2, 2.3, 3.1)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_records import (
    WORKTREE_CREATE_ROUTE,
    identity,
    write_creator,
)
from claude_code_hooks_daemon.core.single_branch import (
    EPHEMERAL_EXPIRED,
    EPHEMERAL_LANDED,
    EPHEMERAL_LIVE,
    ephemeral_branches,
    ephemeral_state,
    expired_unlanded,
    is_ephemeral,
)

_HOUR = 3600.0
_CREATED = 1_000_000.0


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


@pytest.fixture
def config() -> BranchesConfig:
    return BranchesConfig(mode="single-branch", default="main", ephemeral_ttl_hours=2)


def _ephemeral(repo: Path, name: str, *, commit: bool) -> None:
    _git(repo, "branch", name)
    write_creator(repo, name, identity("s", None), WORKTREE_CREATE_ROUTE, now=_CREATED)
    if commit:
        tree = _git(repo, "rev-parse", "main^{tree}").strip()
        tip = _git(repo, "commit-tree", tree, "-p", name, "-m", "work").strip()
        _git(repo, "update-ref", f"refs/heads/{name}", tip)


class TestRecord:
    def test_daemon_made_branch_is_ephemeral(self, repo: Path) -> None:
        _ephemeral(repo, "agent-a.b", commit=False)
        assert is_ephemeral(repo, "agent-a.b") is True
        found = ephemeral_branches(repo)
        assert [(b.name, b.created) for b in found] == [("agent-a.b", _CREATED)]

    def test_hand_made_branch_with_the_same_shape_is_not(self, repo: Path) -> None:
        _git(repo, "branch", "agent-abc")
        assert is_ephemeral(repo, "agent-abc") is False
        assert ephemeral_branches(repo) == []

    def test_other_route_is_not_ephemeral(self, repo: Path) -> None:
        _git(repo, "branch", "feature")
        write_creator(repo, "feature", identity("s", None), "switch", now=_CREATED)
        assert is_ephemeral(repo, "feature") is False

    def test_deleted_ref_is_not_listed(self, repo: Path) -> None:
        _ephemeral(repo, "agent-gone", commit=False)
        _git(repo, "update-ref", "-d", "refs/heads/agent-gone")
        assert ephemeral_branches(repo) == []

    def test_no_repository_lists_nothing(self, tmp_path: Path) -> None:
        assert ephemeral_branches(tmp_path) == []


class TestState:
    def test_branch_at_the_default_tip_is_landed(self, repo: Path, config: BranchesConfig) -> None:
        _ephemeral(repo, "agent-x", commit=False)
        assert ephemeral_state(repo, config, "agent-x", now=_CREATED + 10 * _HOUR) == (
            EPHEMERAL_LANDED
        )

    def test_unlanded_within_ttl_is_live(self, repo: Path, config: BranchesConfig) -> None:
        _ephemeral(repo, "agent-x", commit=True)
        assert ephemeral_state(repo, config, "agent-x", now=_CREATED + _HOUR) == EPHEMERAL_LIVE

    def test_unlanded_past_ttl_is_expired(self, repo: Path, config: BranchesConfig) -> None:
        _ephemeral(repo, "agent-x", commit=True)
        assert ephemeral_state(repo, config, "agent-x", now=_CREATED + 3 * _HOUR) == (
            EPHEMERAL_EXPIRED
        )

    def test_merged_into_default_is_landed(self, repo: Path, config: BranchesConfig) -> None:
        _ephemeral(repo, "agent-x", commit=True)
        _git(repo, "merge", "-q", "--ff-only", "agent-x")
        assert ephemeral_state(repo, config, "agent-x", now=_CREATED + 3 * _HOUR) == (
            EPHEMERAL_LANDED
        )

    def test_expired_unlanded_lists_only_the_overdue(
        self, repo: Path, config: BranchesConfig
    ) -> None:
        _ephemeral(repo, "agent-old", commit=True)
        _ephemeral(repo, "agent-landed", commit=False)
        expired = expired_unlanded(repo, config, now=_CREATED + 3 * _HOUR)
        assert [b.name for b in expired] == ["agent-old"]

    def test_feature_branch_mode_never_expires(self, repo: Path) -> None:
        _ephemeral(repo, "agent-old", commit=True)
        assert expired_unlanded(repo, BranchesConfig(default="main"), now=1e12) == []
