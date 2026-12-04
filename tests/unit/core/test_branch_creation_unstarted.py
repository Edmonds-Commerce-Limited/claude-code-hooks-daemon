"""The creation guard reads a just-created branch as open work, as the inventory does (N826).

Plan 00646 Task 2.6 made the inventory treat a local branch at the default tip with
no commit of its own, younger than ``branches.unstarted_grace_hours``, as OPEN. The
creation guard, ``branch-preflight`` and the pool banner read their pools through
``branch_creation.read_pools``, which asked ``git for-each-ref --merged`` alone, so
such a branch still filled the merged pool. Real repositories throughout.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_creation import read_pools
from claude_code_hooks_daemon.core.branch_inventory import Pool, build_inventory, pool_of
from claude_code_hooks_daemon.core.branch_reflog import ReflogEntry, unstarted_names
from tests.conftest import HERMETIC_GIT_EMAIL
from tests.support.git_fixtures import age_branch_reflog

_CONFIG = BranchesConfig(default="main", unstarted_grace_hours=24)
_NOW = 1_000_000.0
_GRACE = 24 * 3600.0


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _commit(repo: Path, name: str) -> None:
    (repo / name).write_text(f"{name}\n")
    _git(repo, "add", name)
    _git(repo, "commit", "-q", "-m", name)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", HERMETIC_GIT_EMAIL)
    _git(root, "config", "user.name", "t")
    _git(root, "config", "commit.gpgsign", "false")
    _commit(root, "base")
    return root


def _names(repo: Path, pool: Pool, config: BranchesConfig = _CONFIG) -> set[str]:
    return {work.name for work in read_pools(repo, config).groups[pool]}


class TestReadPoolsUnstarted:
    def test_a_just_created_branch_is_open_not_merged(self, repo: Path) -> None:
        _git(repo, "branch", "fresh")
        assert "fresh" in _names(repo, Pool.OPEN)
        assert "fresh" not in _names(repo, Pool.MERGED)

    def test_a_just_created_worktree_branch_is_open_not_merged(self, repo: Path) -> None:
        _git(repo, "worktree", "add", "-q", "-b", "fresh", str(repo.parent / "wt"), "main")
        assert "fresh" in _names(repo, Pool.OPEN)
        assert "fresh" not in _names(repo, Pool.MERGED)

    def test_past_the_window_it_is_merged(self, repo: Path) -> None:
        _git(repo, "branch", "old")
        age_branch_reflog(repo, "old", hours=25)
        assert "old" in _names(repo, Pool.MERGED)
        assert "old" not in _names(repo, Pool.OPEN)

    def test_the_window_is_configurable(self, repo: Path) -> None:
        _git(repo, "branch", "recent")
        age_branch_reflog(repo, "recent", hours=3)
        short = BranchesConfig(default="main", unstarted_grace_hours=2)
        assert "recent" in _names(repo, Pool.MERGED, short)

    def test_a_branch_with_a_commit_then_merged_is_merged(self, repo: Path) -> None:
        _git(repo, "checkout", "-q", "-b", "worked")
        _commit(repo, "work")
        _git(repo, "checkout", "-q", "main")
        _git(repo, "merge", "-q", "--ff-only", "worked")
        assert "worked" in _names(repo, Pool.MERGED)

    def test_an_unreadable_reflog_holds_it_open_only_while_young(self, repo: Path) -> None:
        _git(repo, "branch", "norlog")
        _git(repo, "config", "core.logAllRefUpdates", "false")
        log = repo / ".git" / "logs" / "refs" / "heads" / "norlog"
        log.unlink()
        # No reflog: the loose ref file's time (just now) ages it, so it is young.
        assert "norlog" in _names(repo, Pool.OPEN)


class TestInventoryAgreement:
    """The inventory's pools and the guard's pools are one reading."""

    def test_pool_membership_agrees(self, repo: Path) -> None:
        # Distinct tips, so no same-tip group mixes the verdicts under test.
        _git(repo, "branch", "rebased")
        _git(repo, "branch", "old")
        age_branch_reflog(repo, "old", hours=25)
        _commit(repo, "advance")
        _git(repo, "branch", "fresh")
        _git(repo, "checkout", "-q", "rebased")
        _git(repo, "rebase", "-q", "fresh")
        _git(repo, "checkout", "-q", "main")
        _git(repo, "checkout", "-q", "-b", "worked")
        _commit(repo, "work")
        _git(repo, "checkout", "-q", "main")
        _git(repo, "merge", "-q", "--ff-only", "worked")
        expected = {
            "fresh": Pool.OPEN,
            "rebased": Pool.OPEN,
            "old": Pool.MERGED,
            "worked": Pool.MERGED,
        }

        records = build_inventory(repo, _CONFIG).records
        inventory = {name: pool_of(records[name].state) for name in expected}
        reading = read_pools(repo, _CONFIG).groups
        guard = {
            name: next(
                pool for pool, works in reading.items() if any(name in w.names for w in works)
            )
            for name in expected
        }

        assert inventory == expected
        assert guard == inventory


class TestUnstartedNames:
    def _entries(self, subject: str, age: float) -> tuple[ReflogEntry, ...]:
        return (ReflogEntry(int(_NOW - age), subject),)

    def test_young_without_a_commit_is_unstarted(self) -> None:
        reflogs = {"a": self._entries("branch: Created from main", 60)}
        found = unstarted_names(
            ["a"], reflogs, now=_NOW, grace_seconds=_GRACE, fallback_created=lambda _name: 0
        )
        assert found == {"a"}

    def test_a_commit_makes_it_started(self) -> None:
        reflogs = {"a": self._entries("commit: x", 60)}
        found = unstarted_names(
            ["a"], reflogs, now=_NOW, grace_seconds=_GRACE, fallback_created=lambda _name: 0
        )
        assert found == set()

    def test_old_is_not_unstarted(self) -> None:
        reflogs = {"a": self._entries("branch: Created from main", _GRACE + 5)}
        found = unstarted_names(
            ["a"], reflogs, now=_NOW, grace_seconds=_GRACE, fallback_created=lambda _name: 0
        )
        assert found == set()

    def test_an_unreadable_batch_is_aged_by_the_fallback(self) -> None:
        stamps = {"young": int(_NOW - 60), "old": int(_NOW - _GRACE - 60)}
        found = unstarted_names(
            ["young", "old"],
            None,
            now=_NOW,
            grace_seconds=_GRACE,
            fallback_created=lambda name: stamps[name],
        )
        assert found == {"young"}

    def test_a_name_with_no_entries_is_aged_by_the_fallback(self) -> None:
        found = unstarted_names(
            ["a"], {}, now=_NOW, grace_seconds=_GRACE, fallback_created=lambda _name: int(_NOW)
        )
        assert found == {"a"}
