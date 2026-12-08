"""The park clock runs from the FIRST park of the same work (Plan 00637 D9).

A re-park with a new reason keeps the first park's clock, so it does not renew the
time box; a park of different work (history the recorded park is not part of, or a
branch whose park was cleared) starts a fresh clock.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_inventory import BranchState, build_inventory
from claude_code_hooks_daemon.core.branch_park import (
    ParkRecord,
    clear_park_record,
    park_branch,
    park_covers_tip,
    read_park_record,
    read_park_records,
    write_park_record,
)
from tests.support.git_fixtures import git_setup_timeout

_DAY = 86400
_OLD = 1_000_000_000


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
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "Tess")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    _git(root, "checkout", "-q", "-b", "work")
    (root / "f.txt").write_text("x")
    _git(root, "add", "f.txt")
    _git(root, "commit", "-q", "-m", "work")
    _git(root, "checkout", "-q", "main")
    return root


def _keys(repo: Path) -> str:
    """The config keys left under ``branch.work.`` ("" when none)."""
    listing = subprocess.run(
        ["git", "-C", str(repo), "config", "--name-only", "--get-regexp", r"^branch\.work\."],
        check=False,
        capture_output=True,
        text=True,
        timeout=git_setup_timeout(),
    )
    return listing.stdout.strip()


def _write_legacy_record(repo: Path) -> None:
    """A record as written before the first-park key existed."""
    sha = _git(repo, "rev-parse", "work")
    write_park_record(repo, "work", ParkRecord(sha, "legacy", _OLD, "Tess"))
    assert "hooksdaemonparkedfirstat" not in _keys(repo).lower()


def _age_first_park(repo: Path) -> ParkRecord:
    """Rewrite the standing record as if the first park happened at ``_OLD``."""
    record = read_park_record(repo, "work")
    assert record is not None
    old = ParkRecord(record.sha, record.reason, _OLD, record.parked_by, first_parked_at=_OLD)
    write_park_record(repo, "work", old)
    return old


def _record(repo: Path) -> ParkRecord:
    record = read_park_record(repo, "work")
    assert record is not None
    return record


class TestTheClockStartsAtTheFirstPark:
    def test_a_first_park_starts_the_clock_when_it_is_parked(self, repo: Path) -> None:
        park_branch(repo, "work", reason="waiting on review", remote="origin", push=False)
        record = _record(repo)
        assert record.first_parked_at is None
        assert record.clock_start == record.parked_at
        assert "hooksdaemonparkedfirstat" not in _keys(repo).lower()

    def test_a_re_park_with_a_new_reason_keeps_the_first_clock(self, repo: Path) -> None:
        park_branch(repo, "work", reason="waiting on review", remote="origin", push=False)
        _age_first_park(repo)
        park_branch(repo, "work", reason="still waiting on review", remote="origin", push=False)
        record = _record(repo)
        assert record.reason == "still waiting on review"
        assert record.parked_at > _OLD
        assert record.clock_start == _OLD

    def test_a_record_only_re_park_keeps_the_first_clock(self, repo: Path) -> None:
        park_branch(repo, "work", reason="waiting", remote="origin", commit=False)
        _age_first_park(repo)
        park_branch(repo, "work", reason="waiting longer", remote="origin", commit=False)
        assert _record(repo).clock_start == _OLD

    def test_a_park_after_new_commits_on_the_same_work_keeps_the_clock(self, repo: Path) -> None:
        park_branch(repo, "work", reason="waiting", remote="origin", push=False)
        _age_first_park(repo)
        later = _git(repo, "commit-tree", "-p", "work", "-m", "more work", "work^{tree}")
        _git(repo, "update-ref", "refs/heads/work", later)
        park_branch(repo, "work", reason="waiting after more work", remote="origin", push=False)
        assert _record(repo).clock_start == _OLD


class TestDifferentWorkStartsAFreshClock:
    def test_rewritten_history_starts_a_fresh_clock(self, repo: Path) -> None:
        park_branch(repo, "work", reason="waiting", remote="origin", push=False)
        _age_first_park(repo)
        _git(repo, "branch", "-f", "work", "main")
        park_branch(repo, "work", reason="new work on the old name", remote="origin", push=False)
        assert _record(repo).clock_start > _OLD

    def test_a_park_after_the_record_was_cleared_starts_a_fresh_clock(self, repo: Path) -> None:
        park_branch(repo, "work", reason="waiting", remote="origin", push=False)
        _age_first_park(repo)
        assert clear_park_record(repo, "work") is not None
        assert _keys(repo) == ""
        park_branch(repo, "work", reason="waiting again", remote="origin", push=False)
        assert _record(repo).clock_start > _OLD


class TestTheRecord:
    def test_a_record_without_a_first_park_time_starts_at_its_park(self, repo: Path) -> None:
        _write_legacy_record(repo)
        record = read_park_records(repo)["work"]
        assert record.first_parked_at is None
        assert record.clock_start == _OLD

    def test_a_first_park_time_after_the_park_is_ignored(self, repo: Path) -> None:
        _write_legacy_record(repo)
        _git(repo, "config", "branch.work.hooksDaemonParkedFirstAt", str(_OLD + _DAY))
        record = _record(repo)
        assert record.first_parked_at is None
        assert record.clock_start == _OLD

    def test_a_non_integer_first_park_time_is_ignored(self, repo: Path) -> None:
        _write_legacy_record(repo)
        _git(repo, "config", "branch.work.hooksDaemonParkedFirstAt", "soon")
        assert _record(repo).clock_start == _OLD
        assert clear_park_record(repo, "work") is not None
        assert _keys(repo) == ""

    def test_clearing_a_legacy_record_needs_no_first_park_key(self, repo: Path) -> None:
        _write_legacy_record(repo)
        assert clear_park_record(repo, "work") is not None
        assert _keys(repo) == ""


class TestThePoolsSeeTheFirstPark:
    def test_a_trailer_re_park_is_as_old_as_the_first_park(self, repo: Path) -> None:
        park_branch(repo, "work", reason="waiting", remote="origin", push=False)
        _age_first_park(repo)
        park_branch(repo, "work", reason="still waiting", remote="origin", push=False)
        record = build_inventory(repo, BranchesConfig(default="main")).records["work"]
        assert record.state == BranchState.PARKED
        assert record.parked_reason == "still waiting"
        assert record.age_days is not None and record.age_days > 365


class TestCoverage:
    def test_a_followed_park_ends_by_the_first_park_not_the_latest(self) -> None:
        import time

        now = int(time.time())
        record = ParkRecord("a" * 40, "r", now, "Tess", first_parked_at=now - 30 * _DAY)
        covered = park_covers_tip(
            record, "b" * 40, max_age_days=14, is_ancestor=lambda _a, _d: True
        )
        assert covered is False
