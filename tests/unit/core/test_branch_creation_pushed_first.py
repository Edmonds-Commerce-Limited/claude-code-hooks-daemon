"""A landing branch pushed at the default tip before it exists locally is open work (GitHub #797).

The landing flow pushes ``ci/<topic>`` at the default tip with no commit of its own,
then creates the local tracking copy. While young, that branch is unstarted whichever
ref came first, and the merged-pool refusal never counts the branch being created.
Real repositories throughout.
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path
from typing import Final

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core.branch_creation import creation_report, read_pools
from claude_code_hooks_daemon.core.branch_inventory import Pool
from tests.conftest import HERMETIC_GIT_EMAIL

LANDING: Final[str] = "ci/landing"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "commit.gpgsign=false", *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    root = tmp_path / "repo"
    _git(tmp_path, "clone", "-q", str(remote), str(root))
    _git(root, "config", "user.email", HERMETIC_GIT_EMAIL)
    _git(root, "config", "user.name", "t")
    _git(root, "checkout", "-q", "-b", "main")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    _git(root, "push", "-q", "-u", "origin", "main")
    _git(root, "remote", "set-head", "origin", "main")
    return root


def _push_at_tip(repo: Path, name: str) -> None:
    """Push ``name`` at the default tip without ever creating it locally."""
    _git(repo, "push", "-q", "origin", f"main:refs/heads/{name}")


def _age_remote_ref(repo: Path, name: str, *, hours: int) -> None:
    then = time.time() - hours * 3600
    os.utime(repo / ".git" / "refs" / "remotes" / "origin" / name, (then, then))


def _config(**extra: object) -> BranchesConfig:
    return BranchesConfig.model_validate(
        {
            "default": "main",
            "unstarted_grace_hours": 24,
            "wip": {"cap": 1, "mode": "block", "creation_grace": 0},
            "duplicates": {"mode": "off"},
            **extra,
        }
    )


def _names(repo: Path, pool: Pool, config: BranchesConfig) -> set[str]:
    return {work.name for work in read_pools(repo, config).groups[pool]}


def _open_work(repo: Path, name: str) -> None:
    _git(repo, "checkout", "-q", "-b", name, "main")
    (repo / f"{name}.txt").write_text(name)
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", name)
    _git(repo, "push", "-q", "origin", name)
    _git(repo, "checkout", "-q", "main")


class TestPushedFirstIsUnstarted:
    def test_a_young_remote_only_branch_at_the_tip_is_open(self, repo: Path) -> None:
        _push_at_tip(repo, LANDING)
        assert LANDING in _names(repo, Pool.OPEN, _config())
        assert LANDING not in _names(repo, Pool.MERGED, _config())

    def test_past_the_window_a_remote_only_branch_is_merged(self, repo: Path) -> None:
        _push_at_tip(repo, LANDING)
        _age_remote_ref(repo, LANDING, hours=25)
        assert LANDING in _names(repo, Pool.MERGED, _config())
        assert LANDING not in _names(repo, Pool.OPEN, _config())

    def test_the_window_is_configurable(self, repo: Path) -> None:
        _push_at_tip(repo, LANDING)
        _age_remote_ref(repo, LANDING, hours=3)
        short = _config(unstarted_grace_hours=2)
        assert LANDING in _names(repo, Pool.MERGED, short)

    def test_a_remote_branch_at_an_older_tip_is_merged(self, repo: Path) -> None:
        _push_at_tip(repo, LANDING)
        _git(repo, "commit", "-q", "--allow-empty", "-m", "advance")
        _git(repo, "push", "-q", "origin", "main")
        assert LANDING in _names(repo, Pool.MERGED, _config())

    def test_a_branch_with_a_local_and_a_remote_ref_is_one_open_work(self, repo: Path) -> None:
        _push_at_tip(repo, LANDING)
        _git(repo, "switch", "-q", "-c", LANDING, "--track", f"origin/{LANDING}")
        _git(repo, "switch", "-q", "main")
        config = _config()
        assert [w.name for w in read_pools(repo, config).groups[Pool.OPEN]] == [LANDING]
        assert LANDING not in _names(repo, Pool.MERGED, config)

    def test_an_unreadable_remote_ref_age_falls_back_to_the_tip_date(self, repo: Path) -> None:
        _push_at_tip(repo, LANDING)
        _git(repo, "pack-refs", "--all")
        # Packed: no loose file to age it, so the tip commit (just made) ages it: young.
        assert LANDING in _names(repo, Pool.OPEN, _config())


class TestMergedPoolNeverCountsTheNewBranch:
    def _stale_pool(self, repo: Path) -> None:
        _push_at_tip(repo, "done")
        _age_remote_ref(repo, "done", hours=48)
        _git(repo, "commit", "-q", "--allow-empty", "-m", "advance")
        _git(repo, "push", "-q", "origin", "main")
        _push_at_tip(repo, LANDING)
        _age_remote_ref(repo, LANDING, hours=48)
        for name in ("one", "two", "three"):
            _open_work(repo, name)

    def test_the_branch_being_created_is_not_counted_against_the_creation(self, repo: Path) -> None:
        self._stale_pool(repo)
        config = _config(merged={"cap": 1})
        report = creation_report(repo, config, "ci/landing")
        refusing = [b for b in report.blockers if b.rule_id == RuleID.BRANCH_MERGED_POOL]
        assert not any(b.refuses for b in refusing)

    def test_another_name_is_still_refused_by_the_same_pool(self, repo: Path) -> None:
        self._stale_pool(repo)
        config = _config(merged={"cap": 1})
        report = creation_report(repo, config, "fresh")
        merged = next(b for b in report.blockers if b.rule_id == RuleID.BRANCH_MERGED_POOL)
        assert merged.refuses is True
