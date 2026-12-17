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
from claude_code_hooks_daemon.core.active_wip import add_active_wip
from claude_code_hooks_daemon.core.branch_creation import (
    creation_report,
    creation_verdict,
    read_pools,
)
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
    """Age the remote-tracking ref: its own reflog entries and its loose file's time."""
    then = time.time() - hours * 3600
    log = repo / ".git" / "logs" / "refs" / "remotes" / "origin" / name
    if log.exists():
        lines = []
        for line in log.read_text(encoding="utf-8").splitlines():
            head, _, rest = line.partition("\t")
            fields = head.split(" ")
            fields[-2] = str(int(then))
            lines.append(f"{' '.join(fields)}\t{rest}")
        log.write_text("\n".join(lines) + "\n", encoding="utf-8")
    loose = repo / ".git" / "refs" / "remotes" / "origin" / name
    if loose.exists():
        os.utime(loose, (then, then))


def _drop_remote_reflog(repo: Path, name: str) -> None:
    (repo / ".git" / "logs" / "refs" / "remotes" / "origin" / name).unlink()


def _push_at_old_tip(repo: Path, name: str, *, days: int) -> None:
    """Advance main with a commit dated ``days`` ago, then push ``name`` at that tip."""
    stamp = f"@{int(time.time()) - days * 86_400} +0000"
    env = {**os.environ, "GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp}
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-q", "--allow-empty", "-m", "old"],
        check=True,
        capture_output=True,
        env=env,
    )
    _git(repo, "push", "-q", "origin", "main")
    _push_at_tip(repo, name)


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

    def test_a_fresh_clones_merged_remote_branch_at_the_tip_is_merged(
        self, repo: Path, tmp_path: Path
    ) -> None:
        _push_at_old_tip(repo, LANDING, days=2)
        fresh = tmp_path / "fresh"
        _git(tmp_path, "clone", "-q", str(tmp_path / "remote.git"), str(fresh))
        _git(fresh, "config", "user.email", HERMETIC_GIT_EMAIL)
        assert LANDING not in _names(fresh, Pool.OPEN, _config())
        assert LANDING in _names(fresh, Pool.MERGED, _config())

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

    def test_a_packed_ref_at_an_old_tip_with_no_reflog_is_merged(self, repo: Path) -> None:
        _push_at_old_tip(repo, LANDING, days=40)
        _drop_remote_reflog(repo, LANDING)
        _git(repo, "pack-refs", "--all")
        # No reflog and no loose file: the old tip commit ages it past the window.
        assert LANDING in _names(repo, Pool.MERGED, _config())
        assert LANDING not in _names(repo, Pool.OPEN, _config())

    def test_a_packed_ref_at_an_old_tip_with_a_fresh_reflog_stays_unstarted(
        self, repo: Path
    ) -> None:
        _push_at_old_tip(repo, LANDING, days=40)
        _git(repo, "pack-refs", "--all")
        # The reflog survives packing and says the push was just now.
        assert LANDING in _names(repo, Pool.OPEN, _config())
        assert LANDING not in _names(repo, Pool.MERGED, _config())

    def test_the_reflog_ages_a_remote_ref_before_its_file_time(self, repo: Path) -> None:
        _push_at_tip(repo, LANDING)
        _age_remote_ref(repo, LANDING, hours=48)
        loose = repo / ".git" / "refs" / "remotes" / "origin" / LANDING
        now = time.time()
        os.utime(loose, (now, now))
        assert LANDING in _names(repo, Pool.MERGED, _config())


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


class TestCreatingTheLocalCopyOfAPushedFirstLanding:
    """The reported flow: push at the tip, then ``switch -c <name> --track origin/<name>``."""

    def _pool_at_the_backstop(self, repo: Path) -> BranchesConfig:
        """Two other open branches at cap 2 with a grace of 1: one more would refuse."""
        _push_at_tip(repo, LANDING)
        for name in ("one", "two"):
            _open_work(repo, name)
        return _config(wip={"cap": 2, "mode": "block", "creation_grace": 1}, merged={"cap": 1})

    def _stale_labels(self, repo: Path) -> dict[str, dict[str, str | None]]:
        tip = _git(repo, "rev-parse", "main")
        return {LANDING: {"group": "merged", "remote_tip": tip, "stale": "true"}}

    def test_a_young_landing_is_not_refused_by_any_section(self, repo: Path) -> None:
        config = self._pool_at_the_backstop(repo)
        report = creation_report(repo, config, LANDING)
        assert report.may_create is True
        assert not any(section.refuses for section in report.blockers)
        assert creation_verdict(repo, config, LANDING).decision != "deny"

    def test_a_young_landing_marked_stale_by_the_snapshot_is_not_refused(self, repo: Path) -> None:
        config = self._pool_at_the_backstop(repo)
        report = creation_report(repo, config, LANDING, labels=self._stale_labels(repo))
        assert report.may_create is True
        assert not any(section.refuses for section in report.blockers)

    def test_an_aged_landing_marked_stale_is_not_refused_either(self, repo: Path) -> None:
        config = self._pool_at_the_backstop(repo)
        _age_remote_ref(repo, LANDING, hours=48)
        report = creation_report(repo, config, LANDING, labels=self._stale_labels(repo))
        assert report.may_create is True

    def test_a_ledger_entry_for_the_landing_is_not_charged_against_its_own_creation(
        self, repo: Path
    ) -> None:
        config = self._pool_at_the_backstop(repo)
        add_active_wip(repo, LANDING, "seat-a", "landing in progress", remote="origin")
        report = creation_report(repo, config, LANDING)
        assert report.may_create is True
        assert not any(section.refuses for section in report.blockers)

    def test_a_ledger_entry_still_counts_for_another_name(self, repo: Path) -> None:
        config = self._pool_at_the_backstop(repo)
        add_active_wip(repo, LANDING, "seat-a", "landing in progress", remote="origin")
        assert creation_report(repo, config, "fresh").may_create is False

    def test_an_agent_name_is_never_excluded(self, repo: Path) -> None:
        config = self._pool_at_the_backstop(repo)
        report = creation_report(repo, config, LANDING, name_is_branch=False)
        assert report.may_create is False

    def test_another_new_branch_is_still_refused_at_the_backstop(self, repo: Path) -> None:
        config = self._pool_at_the_backstop(repo)
        report = creation_report(repo, config, "fresh")
        assert report.may_create is False
