"""The creation guard reads a just-created branch as open work, as the inventory does (N826).

Plan 00646 Task 2.6 made the inventory treat a local branch at the default tip with
no commit of its own, younger than ``branches.unstarted_grace_hours``, as OPEN. The
creation guard, ``branch-preflight`` and the pool banner read their pools through
``branch_creation.read_pools``, which asked ``git for-each-ref --merged`` alone, so
such a branch still filled the merged pool. Real repositories throughout.
"""

from __future__ import annotations

import logging
import os
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_creation
from claude_code_hooks_daemon.core.branch_creation import read_pools
from claude_code_hooks_daemon.core.branch_inventory import Pool, build_inventory, pool_of
from claude_code_hooks_daemon.core.branch_reflog import (
    ReflogEntry,
    creation_time,
    unstarted_names,
)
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


def _drop_reflog(repo: Path, name: str) -> None:
    (repo / ".git" / "logs" / "refs" / "heads" / name).unlink()


def _age_ref_file(repo: Path, name: str, *, hours: int) -> None:
    """Set the loose ref file's time (a reflog-less branch is aged by it) to ``hours`` ago."""
    then = time.time() - hours * 3600
    os.utime(repo / ".git" / "refs" / "heads" / name, (then, then))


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

    def test_a_young_branch_at_an_older_main_commit_is_merged_not_open(self, repo: Path) -> None:
        """N951: main moved on, so the branch sits at a commit main already holds: finished."""
        _git(repo, "branch", "finished")
        _commit(repo, "advance")
        assert "finished" in _names(repo, Pool.MERGED)
        assert "finished" not in _names(repo, Pool.OPEN)

    def test_the_inventory_reads_a_young_branch_at_an_older_main_commit_as_merged(
        self, repo: Path
    ) -> None:
        _git(repo, "branch", "finished")
        _git(repo, "branch", "fresh")
        _commit(repo, "advance")
        _git(repo, "branch", "fresh2")
        records = build_inventory(repo, _CONFIG).records
        assert pool_of(records["finished"].state) == Pool.MERGED
        assert pool_of(records["fresh2"].state) == Pool.OPEN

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

    def test_a_missing_reflog_holds_it_open_only_while_young(self, repo: Path) -> None:
        _git(repo, "branch", "norlog")
        _drop_reflog(repo, "norlog")
        # No reflog: the loose ref file's time (just now) ages it, so it is young.
        assert "norlog" in _names(repo, Pool.OPEN)
        _age_ref_file(repo, "norlog", hours=25)
        assert "norlog" in _names(repo, Pool.MERGED)

    def test_a_failed_reflog_read_holds_a_branch_open_only_while_young(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        # Distinct tips, so one same-tip group does not carry both verdicts.
        _git(repo, "branch", "old")
        _age_ref_file(repo, "old", hours=25)
        _commit(repo, "advance")
        _git(repo, "branch", "young")
        real = branch_creation.run_git

        def failing(repo_path: Path, *args: str, **kwargs: Any) -> Any:
            if args[:2] == ("log", "-g"):
                return subprocess.CompletedProcess(args, 128, "", "reflog exploded")
            return real(repo_path, *args, **kwargs)

        monkeypatch.setattr(branch_creation, "run_git", failing)
        with caplog.at_level(logging.INFO, logger=branch_creation.logger.name):
            assert "young" in _names(repo, Pool.OPEN)
            assert "old" in _names(repo, Pool.MERGED)
        assert "reflog exploded" in caplog.text

    def test_only_work_branches_have_their_reflog_read(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _git(repo, "branch", "fresh")
        asked: list[tuple[str, ...]] = []
        real = branch_creation.run_git

        def spying(repo_path: Path, *args: str, **kwargs: Any) -> Any:
            if args[:2] == ("log", "-g"):
                asked.append(args)
            return real(repo_path, *args, **kwargs)

        monkeypatch.setattr(branch_creation, "run_git", spying)
        read_pools(repo, _CONFIG)
        assert len(asked) == 1
        assert "refs/heads/fresh" in asked[0]
        assert "refs/heads/main" not in asked[0]


class TestInventoryAgreement:
    """The inventory's pools and the guard's pools are one reading."""

    def test_pool_membership_agrees(self, repo: Path) -> None:
        # Distinct tips, so no same-tip group mixes the verdicts under test.
        _git(repo, "branch", "rebased")
        _git(repo, "branch", "old")
        age_branch_reflog(repo, "old", hours=25)
        _commit(repo, "advance")
        _git(repo, "checkout", "-q", "-b", "worked")
        _commit(repo, "work")
        _git(repo, "checkout", "-q", "main")
        _git(repo, "merge", "-q", "--ff-only", "worked")
        _commit(repo, "advance again")
        # Created at main's current tip, so it is the only place a branch is still new.
        _git(repo, "branch", "fresh")
        _git(repo, "checkout", "-q", "rebased")
        _git(repo, "rebase", "-q", "fresh")
        _git(repo, "checkout", "-q", "main")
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


class TestInventoryAgreementWithoutAReflog:
    """A branch with no reflog is aged by one rule, whoever reads it."""

    def test_pool_membership_agrees_for_reflog_less_branches(self, repo: Path) -> None:
        _commit(repo, "one")
        _commit(repo, "two")
        _git(repo, "branch", "nolog-old")
        _commit(repo, "three")
        _git(repo, "branch", "nolog-young")
        _git(repo, "worktree", "add", "-q", "-b", "wt", str(repo.parent / "wt"), "main")
        for name in ("nolog-young", "nolog-old", "wt"):
            _drop_reflog(repo, name)
        _age_ref_file(repo, "nolog-old", hours=25)
        # The worktree is young whatever its ref file says: it wins over the ref's time.
        _age_ref_file(repo, "wt", hours=25)
        expected = {"nolog-young": Pool.OPEN, "nolog-old": Pool.MERGED, "wt": Pool.OPEN}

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


class TestCreationTime:
    def _worktree(self, root: Path, *, hours: int) -> Path:
        tree = root / "tree"
        admin = root / "admin"
        tree.mkdir()
        admin.mkdir()
        (tree / ".git").write_text(f"gitdir: {admin}\n", encoding="utf-8")
        stamp = admin / "gitdir"
        stamp.write_text("x", encoding="utf-8")
        then = time.time() - hours * 3600
        os.utime(stamp, (then, then))
        return tree

    def _common(self, root: Path, name: str, *, hours: int) -> Path:
        common = root / "common"
        ref = common / "refs" / "heads" / name
        ref.parent.mkdir(parents=True)
        ref.write_text("sha\n", encoding="utf-8")
        then = time.time() - hours * 3600
        os.utime(ref, (then, then))
        return common

    def test_the_worktree_wins_over_the_ref_file_and_the_tip(self, tmp_path: Path) -> None:
        tree = self._worktree(tmp_path, hours=3)
        common = self._common(tmp_path, "b", hours=30)
        found = creation_time("b", 5, worktrees={"b": tree}, common_dir=common)
        assert abs(found - (time.time() - 3 * 3600)) < 60

    def test_the_ref_file_wins_over_the_tip(self, tmp_path: Path) -> None:
        common = self._common(tmp_path, "b", hours=30)
        found = creation_time("b", 5, worktrees={}, common_dir=common)
        assert abs(found - (time.time() - 30 * 3600)) < 60

    def test_the_tip_date_is_the_last_resort(self, tmp_path: Path) -> None:
        assert creation_time("b", 1234.9, worktrees=None, common_dir=None) == 1234
        assert creation_time("b", 7, worktrees={}, common_dir=tmp_path) == 7
