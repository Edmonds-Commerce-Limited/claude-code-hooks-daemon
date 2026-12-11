"""Ephemeral sub-agent branches in single-branch mode (Plan 00654 Task 1.2).

The record is the creator record WorktreeCreate already writes (route
``worktree_create`` and a creation time). A branch made any other way, or one
whose name merely looks like a WorktreeCreate name, is not ephemeral.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.branch_records import WORKTREE_CREATE_ROUTE, write_creator
from claude_code_hooks_daemon.core.ephemeral_branches import (
    EphemeralBranch,
    ephemeral_branches,
    expired_unlanded,
    is_ephemeral,
    landed,
)

HOUR = 3600.0
T0 = 1_800_000_000.0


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


def _branch(repo: Path, name: str, *, route: str, created: float, commit: bool) -> None:
    _git(repo, "branch", name)
    write_creator(repo, name, "s1:", route, now=created)
    if commit:
        _git(repo, "switch", "-q", name)
        _git(repo, "commit", "-q", "--allow-empty", "-m", f"work on {name}")
        _git(repo, "switch", "-q", "main")


class TestRecord:
    def test_a_worktree_create_branch_is_ephemeral(self, repo: Path) -> None:
        _branch(repo, "agent-1", route=WORKTREE_CREATE_ROUTE, created=T0, commit=False)
        assert ephemeral_branches(repo) == (EphemeralBranch("agent-1", T0),)
        assert is_ephemeral(repo, "agent-1") is True

    @pytest.mark.parametrize("route", ["worktree", "switch", "branch", "checkout"])
    def test_other_routes_are_not_ephemeral(self, repo: Path, route: str) -> None:
        _branch(repo, "feat", route=route, created=T0, commit=False)
        assert ephemeral_branches(repo) == ()
        assert is_ephemeral(repo, "feat") is False

    def test_a_worktree_create_shaped_name_without_a_record_is_not_ephemeral(
        self, repo: Path
    ) -> None:
        _git(repo, "branch", "agent-abc-1234abcd")
        assert is_ephemeral(repo, "agent-abc-1234abcd") is False

    def test_a_record_whose_branch_is_gone_is_not_listed(self, repo: Path) -> None:
        _branch(repo, "agent-1", route=WORKTREE_CREATE_ROUTE, created=T0, commit=False)
        _git(repo, "branch", "-D", "agent-1")
        assert ephemeral_branches(repo) == ()


class TestLanded:
    def test_a_branch_merged_into_default_has_landed(self, repo: Path) -> None:
        _branch(repo, "agent-1", route=WORKTREE_CREATE_ROUTE, created=T0, commit=True)
        _git(repo, "merge", "-q", "--ff-only", "agent-1")
        assert landed(repo, "agent-1", "main") is True

    def test_a_branch_with_its_own_commit_has_not_landed(self, repo: Path) -> None:
        _branch(repo, "agent-1", route=WORKTREE_CREATE_ROUTE, created=T0, commit=True)
        assert landed(repo, "agent-1", "main") is False


class TestExpiredUnlanded:
    def test_inside_ttl_is_not_expired(self, repo: Path) -> None:
        _branch(repo, "agent-1", route=WORKTREE_CREATE_ROUTE, created=T0, commit=True)
        assert expired_unlanded(repo, "main", ttl_hours=24, now=T0 + 23 * HOUR) == ()

    def test_past_ttl_and_unlanded_is_expired(self, repo: Path) -> None:
        _branch(repo, "agent-1", route=WORKTREE_CREATE_ROUTE, created=T0, commit=True)
        found = expired_unlanded(repo, "main", ttl_hours=24, now=T0 + 25 * HOUR)
        assert found == (EphemeralBranch("agent-1", T0),)

    def test_past_ttl_but_landed_is_not_expired(self, repo: Path) -> None:
        _branch(repo, "agent-1", route=WORKTREE_CREATE_ROUTE, created=T0, commit=True)
        _git(repo, "merge", "-q", "--ff-only", "agent-1")
        assert expired_unlanded(repo, "main", ttl_hours=24, now=T0 + 25 * HOUR) == ()

    def test_a_named_branch_past_ttl_is_not_judged_here(self, repo: Path) -> None:
        _branch(repo, "feat", route="switch", created=T0, commit=True)
        assert expired_unlanded(repo, "main", ttl_hours=24, now=T0 + 25 * HOUR) == ()
