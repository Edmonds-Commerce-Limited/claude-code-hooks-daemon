"""The park clock runs from the FIRST park of the same work (Plan 00637 Task 4.6, D9)."""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.branch_park import (
    EXPIRED_PARK_ROUTES,
    BranchParkExpired,
    ParkRecord,
    announce_ended_parks,
    park_branch,
    park_expired,
    read_park_histories,
    read_park_record,
)
from tests.support.git_fixtures import git_setup_timeout

_DAY = 86400
_MAX_AGE = 14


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


def _park(repo: Path, reason: str, name: str = "work", max_age: int | None = _MAX_AGE) -> None:
    park_branch(
        repo, name, reason=reason, remote="origin", commit=False, push=False, max_age_days=max_age
    )


def _backdate_first_park(repo: Path, name: str, days: int) -> None:
    first = histories_first_at(repo, name) - days * _DAY
    _git(repo, "config", f"branch.{name}.hooksDaemonParkFirstAt", str(first))


def histories_first_at(repo: Path, name: str) -> int:
    return read_park_histories(repo)[name].first_parked_at


class TestHistory:
    def test_first_park_writes_the_first_park_time(self, repo: Path) -> None:
        before = int(time.time())
        _park(repo, "waiting on review")
        history = read_park_histories(repo)["work"]
        assert before <= history.first_parked_at <= int(time.time())
        record = read_park_record(repo, "work")
        assert record is not None
        assert record.first_parked_at == history.first_parked_at

    def test_a_re_park_with_a_new_reason_keeps_the_first_park_time(self, repo: Path) -> None:
        _park(repo, "waiting on review")
        _backdate_first_park(repo, "work", 3)
        first = histories_first_at(repo, "work")
        _park(repo, "waiting on a second review")
        assert histories_first_at(repo, "work") == first

    def test_unparking_does_not_forget_the_first_park(self, repo: Path) -> None:
        _park(repo, "waiting on review")
        park_branch(repo, "work", reason=None, remote="origin", clear=True, push=False)
        assert read_park_record(repo, "work") is None
        assert "work" in read_park_histories(repo)


class TestExpiry:
    def test_a_re_park_past_the_total_is_refused_with_both_routes(self, repo: Path) -> None:
        _park(repo, "waiting on review")
        _backdate_first_park(repo, "work", _MAX_AGE + 1)
        with pytest.raises(BranchParkExpired) as raised:
            _park(repo, "a brand new reason")
        assert EXPIRED_PARK_ROUTES in str(raised.value)
        assert "branch-reject request" in str(raised.value)
        assert "branches.parked.max_age_days" in str(raised.value)

    def test_the_refused_re_park_changes_nothing(self, repo: Path) -> None:
        _park(repo, "waiting on review")
        _backdate_first_park(repo, "work", _MAX_AGE + 1)
        tip = _git(repo, "rev-parse", "work")
        with pytest.raises(BranchParkExpired):
            _park(repo, "a brand new reason")
        record = read_park_record(repo, "work")
        assert record is not None
        assert record.reason == "waiting on review"
        assert _git(repo, "rev-parse", "work") == tip

    def test_a_re_park_inside_the_total_is_allowed(self, repo: Path) -> None:
        _park(repo, "waiting on review")
        _backdate_first_park(repo, "work", _MAX_AGE - 1)
        _park(repo, "waiting on a second review")
        record = read_park_record(repo, "work")
        assert record is not None
        assert record.reason == "waiting on a second review"

    def test_unpark_then_park_again_is_still_one_clock(self, repo: Path) -> None:
        _park(repo, "waiting on review")
        _backdate_first_park(repo, "work", _MAX_AGE + 1)
        park_branch(repo, "work", reason=None, remote="origin", clear=True, push=False)
        with pytest.raises(BranchParkExpired):
            _park(repo, "waiting again")

    def test_the_same_tip_under_another_name_is_the_same_work(self, repo: Path) -> None:
        _park(repo, "waiting on review")
        _backdate_first_park(repo, "work", _MAX_AGE + 1)
        _git(repo, "branch", "renamed", "work")
        with pytest.raises(BranchParkExpired):
            _park(repo, "waiting under a new name", name="renamed")

    def test_a_branch_built_on_the_parked_tip_is_the_same_work(self, repo: Path) -> None:
        _park(repo, "waiting on review")
        _backdate_first_park(repo, "work", _MAX_AGE + 1)
        _git(repo, "checkout", "-q", "-b", "later", "work")
        (repo / "g.txt").write_text("y")
        _git(repo, "add", "g.txt")
        _git(repo, "commit", "-q", "-m", "more")
        _git(repo, "checkout", "-q", "main")
        with pytest.raises(BranchParkExpired):
            _park(repo, "waiting on the follow-up", name="later")

    def test_unrelated_work_starts_its_own_clock(self, repo: Path) -> None:
        _park(repo, "waiting on review")
        _backdate_first_park(repo, "work", _MAX_AGE + 1)
        _git(repo, "checkout", "-q", "-b", "other", "main")
        (repo / "o.txt").write_text("o")
        _git(repo, "add", "o.txt")
        _git(repo, "commit", "-q", "-m", "other")
        _git(repo, "checkout", "-q", "main")
        _park(repo, "unrelated", name="other")
        assert "other" in read_park_histories(repo)

    def test_no_limit_given_means_no_refusal(self, repo: Path) -> None:
        _park(repo, "waiting on review")
        _backdate_first_park(repo, "work", _MAX_AGE + 1)
        _park(repo, "a brand new reason", max_age=None)


class TestParkExpired:
    def _record(self, parked_at: int, first: int | None = None, paused: int = 0) -> ParkRecord:
        return ParkRecord("a" * 40, "why", parked_at, "me", first, paused)

    def test_the_clock_starts_at_the_first_park(self) -> None:
        now = 100 * _DAY
        record = self._record(now - 1 * _DAY, first=now - 20 * _DAY)
        assert park_expired(record, _MAX_AGE, now=now) is True

    def test_a_record_with_no_history_runs_from_its_own_time(self) -> None:
        now = 100 * _DAY
        assert park_expired(self._record(now - 20 * _DAY), _MAX_AGE, now=now) is True
        assert park_expired(self._record(now - 2 * _DAY), _MAX_AGE, now=now) is False

    def test_paused_time_does_not_count(self) -> None:
        now = 100 * _DAY
        record = self._record(now, first=now - 20 * _DAY, paused=10 * _DAY)
        assert park_expired(record, _MAX_AGE, now=now) is False

    def test_a_block_in_progress_freezes_the_clock_at_its_start(self) -> None:
        now = 100 * _DAY
        record = self._record(now, first=now - 20 * _DAY)
        assert park_expired(record, _MAX_AGE, now=now, blocked_since=now - 10 * _DAY) is False
        assert park_expired(record, _MAX_AGE, now=now, blocked_since=now - 2 * _DAY) is True


class TestHistoryEnds:
    def test_the_history_goes_when_the_branch_is_gone(self, repo: Path) -> None:
        _park(repo, "waiting on review")
        _git(repo, "branch", "-D", "work")
        announce_ended_parks(repo, max_age_days=_MAX_AGE)
        assert "work" not in read_park_histories(repo)
