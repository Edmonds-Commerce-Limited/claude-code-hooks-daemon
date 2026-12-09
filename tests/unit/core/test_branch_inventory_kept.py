"""A parked branch a live completion record holds is open work in the sweep too (Plan 00637 D7).

The creation guard counts a kept branch (vote 3 answered ``complete``) as open work even
when it is parked; the inventory and the sweep's pools read it the same way.
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_creation import read_pools
from claude_code_hooks_daemon.core.branch_inventory import (
    BranchState,
    Pool,
    build_inventory,
    pool_of,
)
from claude_code_hooks_daemon.core.branch_keep import CompletionKeep
from claude_code_hooks_daemon.core.branch_park import park_branch
from claude_code_hooks_daemon.core.branch_reject import RejectStore, main_checkout, new_id
from claude_code_hooks_daemon.core.branch_sweep import pool_count
from tests.support.git_fixtures import age_branch_reflog, git_setup_timeout

_CONFIG = BranchesConfig(default="main")
_DAY = 86_400.0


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
    park_branch(root, "work", reason="waiting", remote="origin", push=False)
    return root


def _keep(repo: Path, *, tip: str, age_days: float = 1.0) -> None:
    """Vote 3 answered complete on ``work`` at ``tip``: its completion record."""
    RejectStore(main_checkout(repo) / _CONFIG.reject.state_dir).write_completion(
        CompletionKeep(
            verdict_id=new_id(),
            branch="work",
            tip=tip,
            commits=(tip,),
            remote="",
            recorded_at=time.time() - age_days * _DAY,
        )
    )


def _work_tip(repo: Path) -> str:
    return _git(repo, "rev-parse", "refs/heads/work^")


class TestKeptParkedBranch:
    def test_without_a_record_the_park_is_parked(self, repo: Path) -> None:
        inventory = build_inventory(repo, _CONFIG)
        assert inventory.records["work"].state == BranchState.PARKED
        assert pool_count(inventory, Pool.PARKED) == 1

    def test_a_live_record_makes_it_open_work(self, repo: Path) -> None:
        _keep(repo, tip=_work_tip(repo))
        inventory = build_inventory(repo, _CONFIG)
        record = inventory.records["work"]
        assert record.state != BranchState.PARKED
        assert pool_of(record.state) == Pool.OPEN
        assert pool_count(inventory, Pool.PARKED) == 0
        assert pool_count(inventory, Pool.OPEN) == 1

    def test_an_overdue_record_still_holds_it_open(self, repo: Path) -> None:
        days = _CONFIG.effective_pool_max_age("merged")
        _keep(repo, tip=_work_tip(repo), age_days=days + 1)
        inventory = build_inventory(repo, _CONFIG)
        assert pool_of(inventory.records["work"].state) == Pool.OPEN

    def test_a_record_of_other_work_under_the_name_holds_nothing(self, repo: Path) -> None:
        other = _git(repo, "commit-tree", "main^{tree}", "-p", "main", "-m", "other work")
        _keep(repo, tip=other)
        inventory = build_inventory(repo, _CONFIG)
        assert inventory.records["work"].state == BranchState.PARKED

    @pytest.mark.parametrize("kept", [True, False])
    def test_the_sweep_and_the_creation_guard_agree(self, repo: Path, kept: bool) -> None:
        if kept:
            _keep(repo, tip=_work_tip(repo))
        inventory = build_inventory(repo, _CONFIG)
        pools = read_pools(repo, _CONFIG)
        for pool in (Pool.OPEN, Pool.PARKED):
            assert pool_count(inventory, pool) == len(pools.groups[pool]), pool
