"""GitHub #1010: the stop-hook ladder sees the staleness the creation guard refuses on.

The creation report refuses on the parked pool when any park is stale, and on the
merged pool (while the open pool is over its cap) when any merged branch is stale,
whatever the pool's count. The ladder used to score count against base only, so a
stale pool under its cap refused creation with no line from the stop hook.
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path
from typing import Literal

import pytest

from claude_code_hooks_daemon.config.models import (
    BranchDuplicatesConfig,
    BranchesConfig,
    BranchMergedConfig,
    BranchParkedConfig,
    BranchWipConfig,
)
from claude_code_hooks_daemon.core.branch_creation import Labels, creation_verdict
from claude_code_hooks_daemon.core.branch_ladder import (
    LadderLevel,
    PoolPressure,
    pressure_lines,
    try_pool_pressures,
)
from claude_code_hooks_daemon.core.branch_sweep import Pool
from tests.conftest import HERMETIC_GIT_EMAIL

_DAY = 86400


def _git(repo: Path, *args: str, at: float | None = None) -> str:
    env = None
    if at is not None:
        stamp = f"@{int(at)} +0000"
        env = {**os.environ, "GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp}
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, env=env
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", HERMETIC_GIT_EMAIL)
    _git(root, "config", "user.name", "t")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    return root


def _park(repo: Path, name: str, *, days_old: float) -> None:
    """A parked branch whose park commit is ``days_old`` days old."""
    at = time.time() - days_old * _DAY
    tree = _git(repo, "rev-parse", "main^{tree}")
    work = _git(repo, "commit-tree", tree, "-p", "main", "-m", f"{name} work", at=at)
    message = f"{name}\n\nParked-Reason: waiting\nParked-By: t"
    sha = _git(repo, "commit-tree", tree, "-p", work, "-m", message, at=at)
    _git(repo, "update-ref", f"refs/heads/{name}", sha)


def _open(repo: Path, name: str) -> None:
    tree = _git(repo, "rev-parse", "main^{tree}")
    sha = _git(repo, "commit-tree", tree, "-p", "main", "-m", name)
    _git(repo, "update-ref", f"refs/heads/{name}", sha)


def _merged(repo: Path, name: str) -> str:
    """A branch main holds by ancestry; its tip."""
    _open(repo, name)
    _git(repo, "merge", "-q", "--no-ff", "-m", f"Merge {name}", name)
    return _git(repo, "rev-parse", f"refs/heads/{name}")


def _config(
    *,
    parked_mode: Literal["block", "warn", "off"] = "block",
    merged_mode: Literal["block", "warn", "off"] = "block",
    wip_cap: int = 5,
) -> BranchesConfig:
    return BranchesConfig(
        default="main",
        wip=BranchWipConfig(cap=wip_cap, mode="block", count_remote=True, creation_grace=0),
        duplicates=BranchDuplicatesConfig(mode="off"),
        parked=BranchParkedConfig(cap=2, max_age_days=7, mode=parked_mode),
        merged=BranchMergedConfig(cap=5, mode=merged_mode),
    )


def _pressure(repo: Path, config: BranchesConfig, pool: Pool, labels: Labels) -> PoolPressure:
    reading = try_pool_pressures(repo, config, labels)
    assert not reading.unreadable
    found = [pressure for pressure in reading.pressures if pressure.pool == pool]
    assert found, f"the ladder reports no {pool.value} pool"
    return found[0]


class TestAStaleParkUnderTheCap:
    def test_creation_refuses_and_the_ladder_says_so(self, repo: Path) -> None:
        _park(repo, "park-a", days_old=30)
        config = _config()
        assert creation_verdict(repo, config, "fresh").decision == "deny"

        pressure = _pressure(repo, config, Pool.PARKED, {})

        assert pressure.level == LadderLevel.BLOCK
        assert pressure.refuses
        assert pressure.stale == ("park-a",)

    def test_the_line_names_the_staleness_not_a_full_pool(self, repo: Path) -> None:
        _park(repo, "park-a", days_old=30)
        pressure = _pressure(repo, _config(), Pool.PARKED, {})

        first = pressure_lines(pressure, now=time.time())[0]

        assert "a new branch is refused" in first
        assert "stale" in first
        assert "AT THE LIMIT" not in first, "the pool is under its cap"

    def test_the_stale_branch_is_the_one_to_close_first(self, repo: Path) -> None:
        _park(repo, "park-fresh", days_old=1)
        _park(repo, "park-old", days_old=30)
        pressure = _pressure(repo, _config(), Pool.PARKED, {})

        assert "park-old" in pressure_lines(pressure, now=time.time())[1]

    def test_a_fresh_park_under_the_cap_stays_silent(self, repo: Path) -> None:
        _park(repo, "park-a", days_old=1)
        config = _config()
        assert creation_verdict(repo, config, "fresh").decision == "allow"
        reading = try_pool_pressures(repo, config, {})
        assert [p for p in reading.pressures if p.pool == Pool.PARKED] == []

    def test_a_warn_mode_parked_pool_does_not_claim_a_refusal(self, repo: Path) -> None:
        _park(repo, "park-a", days_old=30)
        config = _config(parked_mode="warn")
        assert creation_verdict(repo, config, "fresh").decision != "deny"
        reading = try_pool_pressures(repo, config, {})
        assert not any(p.refuses for p in reading.pressures if p.pool == Pool.PARKED)


class TestAStaleMergedBranchUnderTheCap:
    def _stale_label(self, tip: str) -> Labels:
        return {"done": {"group": "merged", "local_tip": tip, "stale": "true"}}

    def test_refuses_while_the_open_pool_is_over_its_cap(self, repo: Path) -> None:
        labels = self._stale_label(_merged(repo, "done"))
        _open(repo, "work-1")
        _open(repo, "work-2")
        config = _config(wip_cap=1)
        verdict = creation_verdict(repo, config, "fresh", labels=labels)
        assert verdict.decision == "deny"

        pressure = _pressure(repo, config, Pool.MERGED, labels)

        assert pressure.level == LadderLevel.BLOCK
        assert pressure.refuses
        assert pressure.stale == ("done",)

    def test_stays_silent_while_the_open_pool_is_within_its_cap(self, repo: Path) -> None:
        # A merged branch is stale from day 0, so a held pool must not escalate on it:
        # creation goes ahead, and every repository with a merged branch would be warned.
        labels = self._stale_label(_merged(repo, "done"))
        config = _config(wip_cap=5)
        assert creation_verdict(repo, config, "fresh", labels=labels).decision != "deny"

        reading = try_pool_pressures(repo, config, labels)

        assert [p for p in reading.pressures if p.pool == Pool.MERGED] == []
