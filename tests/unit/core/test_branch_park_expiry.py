"""An expired park counts as open work and is named with its two routes (Plan 00637 Task 4.6, D9)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig, BranchParkedConfig
from claude_code_hooks_daemon.core.branch_creation import creation_report, read_pools
from claude_code_hooks_daemon.core.branch_inventory import (
    BranchState,
    Pool,
    build_inventory,
    pool_of,
)
from claude_code_hooks_daemon.core.branch_park import park_branch, park_history_for
from claude_code_hooks_daemon.core.branch_sweep import pool_count, render_report
from tests.support.git_fixtures import age_branch_reflog, git_setup_timeout

_CONFIG = BranchesConfig(default="main")
_LONG_AGO = "1000000000"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "commit.gpgsign=false", *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=git_setup_timeout(),
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    root = tmp_path / "repo"
    _git(tmp_path, "clone", "-q", str(remote), str(root))
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    (root / ".git" / "info" / "exclude").write_text("untracked/\n")
    _git(root, "checkout", "-q", "-b", "main")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    _git(root, "push", "-q", "-u", "origin", "main")
    _git(root, "remote", "set-head", "origin", "main")
    _git(root, "checkout", "-q", "-b", "work")
    (root / "f.txt").write_text("x")
    _git(root, "add", "f.txt")
    _git(root, "commit", "-q", "-m", "work")
    _git(root, "checkout", "-q", "main")
    age_branch_reflog(root, "work")
    return root


def _park(repo: Path, *, expired: bool) -> None:
    park_branch(repo, "work", reason="waiting", remote="origin", push=False)
    if expired:
        _expire(repo)


def _expire(repo: Path) -> None:
    history = park_history_for(repo, "work")
    assert history is not None
    _git(repo, "config", f"hooksdaemon.park-{history.first_tip}.firstat", _LONG_AGO)


class TestInventory:
    def test_a_fresh_park_is_in_the_parked_pool(self, repo: Path) -> None:
        _park(repo, expired=False)
        record = build_inventory(repo, _CONFIG).records["work"]
        assert (record.state, record.expired_park) == (BranchState.PARKED, False)

    def test_an_expired_park_is_open_work_not_parked(self, repo: Path) -> None:
        _park(repo, expired=True)
        inventory = build_inventory(repo, _CONFIG)
        record = inventory.records["work"]
        assert record.expired_park is True
        assert record.state != BranchState.PARKED
        assert pool_of(record.state) == Pool.OPEN
        assert pool_count(inventory, Pool.PARKED) == 0
        assert pool_count(inventory, Pool.OPEN) == 1

    def test_a_record_only_park_expires_too(self, repo: Path) -> None:
        park_branch(repo, "work", reason="waiting", remote="origin", commit=False, push=False)
        _expire(repo)
        record = build_inventory(repo, _CONFIG).records["work"]
        assert record.expired_park is True
        assert pool_of(record.state) == Pool.OPEN

    def test_a_trailer_only_park_expires_by_its_commit_age(self, repo: Path) -> None:
        # A park made in another clone: only the trailer commit exists here, no record.
        _git(repo, "checkout", "-q", "work")
        subprocess.run(
            [
                "git",
                "-C",
                str(repo),
                "-c",
                "commit.gpgsign=false",
                "commit",
                "-q",
                "--allow-empty",
                "-m",
                "Park work\n\nParked-Reason: waiting\nParked-By: other",
            ],
            check=True,
            capture_output=True,
            timeout=git_setup_timeout(),
            env={**os.environ, "GIT_COMMITTER_DATE": "@1000000000 +0000"},
        )
        _git(repo, "checkout", "-q", "main")
        record = build_inventory(repo, _CONFIG).records["work"]
        assert record.expired_park is True
        assert pool_of(record.state) == Pool.OPEN

    def test_a_fresh_trailer_only_park_stays_parked(self, repo: Path) -> None:
        _git(repo, "checkout", "-q", "work")
        _git(repo, "commit", "-q", "--allow-empty", "-m", "Park\n\nParked-Reason: waiting")
        _git(repo, "checkout", "-q", "main")
        record = build_inventory(repo, _CONFIG).records["work"]
        assert (record.state, record.expired_park) == (BranchState.PARKED, False)

    def test_parked_mode_off_leaves_the_old_rule(self, repo: Path) -> None:
        _park(repo, expired=True)
        config = BranchesConfig(default="main", parked=BranchParkedConfig(mode="off"))
        assert build_inventory(repo, config).records["work"].expired_park is False


class TestSweepReport:
    def test_the_sweep_names_both_routes(self, repo: Path) -> None:
        _park(repo, expired=True)
        inventory = build_inventory(repo, _CONFIG)
        text = "\n".join(render_report(inventory, _CONFIG, cap=12))
        assert "PARK EXPIRED" in text
        assert "branch-reject request" in text
        assert "resume and complete" in text


class TestCreationGuard:
    def test_the_expired_park_counts_in_the_open_pool(self, repo: Path) -> None:
        _park(repo, expired=True)
        pools = read_pools(repo, _CONFIG)
        assert [work.name for work in pools.groups[Pool.OPEN]] == ["work"]
        assert pools.groups[Pool.PARKED] == []

    def test_a_fresh_park_stays_parked(self, repo: Path) -> None:
        _park(repo, expired=False)
        pools = read_pools(repo, _CONFIG)
        assert [work.name for work in pools.groups[Pool.PARKED]] == ["work"]

    def test_the_report_names_it_with_both_routes(self, repo: Path) -> None:
        _park(repo, expired=True)
        report = creation_report(repo, _CONFIG, "next-thing")
        lines = [line for section in report.sections for line in section.lines]
        named = [line for line in lines if line.startswith("work: parked past")]
        assert len(named) == 1
        assert "branch-reject request" in named[0]
        assert report.may_create is True
