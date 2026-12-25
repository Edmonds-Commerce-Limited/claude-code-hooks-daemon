"""A parked branch stays parked when the sweep's time runs out before it is measured (GitHub #824).

Two sweeps minutes apart gave two answers: the second one ran out of time, listed the parked
branches as not yet classified and counted them as open work against the cap.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig, BranchSweepConfig
from claude_code_hooks_daemon.core.branch_inventory import (
    BUDGET_REASON,
    BranchState,
    Pool,
    build_inventory,
)
from claude_code_hooks_daemon.core.branch_park import park_branch, park_history_for
from claude_code_hooks_daemon.core.branch_sweep import pool_count, render_report
from tests.support.git_fixtures import age_branch_reflog, git_setup_timeout

_NO_TIME = BranchesConfig(default="main", sweep=BranchSweepConfig(budget_ms=0))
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
    _git(root, "checkout", "-q", "-b", "main")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    _git(root, "push", "-q", "-u", "origin", "main")
    _git(root, "remote", "set-head", "origin", "main")
    for name in ("work", "other"):
        _git(root, "checkout", "-q", "-b", name, "main")
        (root / f"{name}.txt").write_text("x")
        _git(root, "add", f"{name}.txt")
        _git(root, "commit", "-q", "-m", name)
        _git(root, "checkout", "-q", "main")
        age_branch_reflog(root, name)
    return root


@pytest.mark.parametrize("commit", [True, False], ids=["trailer", "record only"])
def test_a_parked_branch_stays_parked(repo: Path, commit: bool) -> None:
    park_branch(repo, "work", reason="waiting", remote="origin", commit=commit, push=False)
    inventory = build_inventory(repo, _NO_TIME)
    record = inventory.records["work"]
    assert (record.state, record.parked_reason) == (BranchState.PARKED, "waiting")
    assert record.ahead is None
    assert pool_count(inventory, Pool.PARKED) == 1
    assert pool_count(inventory, Pool.OPEN) == 1, "only the branch nobody parked"
    report = render_report(inventory, _NO_TIME, cap=12)
    assert any("work" in line and "waiting" in line for line in report)


def test_a_branch_nobody_parked_stays_unmeasured(repo: Path) -> None:
    record = build_inventory(repo, _NO_TIME).records["other"]
    assert (record.state, record.reason) == (BranchState.UNCLASSIFIED, BUDGET_REASON)


def test_an_expired_park_stays_unmeasured_and_counts_as_open(repo: Path) -> None:
    park_branch(repo, "work", reason="waiting", remote="origin", push=False)
    history = park_history_for(repo, "work")
    assert history is not None
    _git(repo, "config", f"hooksdaemon.park-{history.first_tip}.firstat", _LONG_AGO)
    inventory = build_inventory(repo, _NO_TIME)
    assert inventory.records["work"].state == BranchState.UNCLASSIFIED
    assert pool_count(inventory, Pool.PARKED) == 0
    assert pool_count(inventory, Pool.OPEN) == 2
