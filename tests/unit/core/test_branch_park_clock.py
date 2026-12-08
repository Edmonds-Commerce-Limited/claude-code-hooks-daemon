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
    begin_park_block,
    clear_park_history,
    end_park_block,
    park_branch,
    park_expired,
    park_history_for,
    read_park_histories,
    read_park_record,
    read_park_records,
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
    """Move the first park of the work ``name`` carried ``days`` further into the past."""
    history = park_history_for(repo, name)
    assert history is not None
    key = f"hooksdaemon.park-{history.first_tip}.firstat"
    _git(repo, "config", key, str(history.first_parked_at - days * _DAY))


def _first_at(repo: Path, name: str) -> int:
    history = park_history_for(repo, name)
    assert history is not None
    return history.first_parked_at


class TestHistory:
    def test_first_park_writes_the_first_park_time(self, repo: Path) -> None:
        before = int(time.time())
        _park(repo, "waiting on review")
        history = park_history_for(repo, "work")
        assert history is not None
        assert before <= history.first_parked_at <= int(time.time())
        assert history.names == ("work",)
        record = read_park_record(repo, "work")
        assert record is not None
        assert record.first_parked_at == history.first_parked_at

    def test_the_history_is_not_stored_under_the_branch(self, repo: Path) -> None:
        _park(repo, "waiting on review")
        branch_keys = _git(repo, "config", "--get-regexp", r"^branch\.work\.").lower()
        assert "firstat" not in branch_keys

    def test_a_re_park_with_a_new_reason_keeps_the_first_park_time(self, repo: Path) -> None:
        _park(repo, "waiting on review")
        _backdate_first_park(repo, "work", 3)
        first = _first_at(repo, "work")
        _park(repo, "waiting on a second review")
        assert _first_at(repo, "work") == first

    def test_unparking_does_not_forget_the_first_park(self, repo: Path) -> None:
        _park(repo, "waiting on review")
        park_branch(repo, "work", reason=None, remote="origin", clear=True, push=False)
        assert read_park_record(repo, "work") is None
        assert park_history_for(repo, "work") is not None

    def test_a_merge_ends_the_history(self, repo: Path) -> None:
        _park(repo, "waiting on review")
        _git(repo, "merge", "-q", "--no-ff", "work", "-m", "merge work")
        _git(repo, "branch", "-D", "work")
        assert read_park_histories(repo) != {}
        announce_ended_parks(repo, max_age_days=_MAX_AGE)
        assert read_park_histories(repo) == {}

    def test_clear_park_history_removes_the_work_history(self, repo: Path) -> None:
        _park(repo, "waiting on review")
        clear_park_history(repo, "work")
        assert read_park_histories(repo) == {}

    def test_a_history_keeps_no_commit_the_default_already_holds(self, repo: Path) -> None:
        _git(repo, "checkout", "-q", "work")
        (repo / "g.txt").write_text("y")
        _git(repo, "add", "g.txt")
        _git(repo, "commit", "-q", "-m", "second")
        _git(repo, "checkout", "-q", "main")
        _park(repo, "waiting on review")
        _git(repo, "merge", "-q", "--ff-only", "work~1")
        _park(repo, "still waiting")
        history = park_history_for(repo, "work")
        assert history is not None
        assert _git(repo, "rev-parse", "work~1") not in history.commits
        assert _git(repo, "rev-parse", "work") in history.commits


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

    def test_copy_delete_and_park_the_copy_keeps_the_clock(self, repo: Path) -> None:
        _park(repo, "waiting on review")
        _backdate_first_park(repo, "work", _MAX_AGE + 1)
        _git(repo, "branch", "copy", "work")
        _git(repo, "branch", "-D", "work")
        assert park_history_for(repo, "work") is not None
        with pytest.raises(BranchParkExpired):
            _park(repo, "parking the copy", name="copy")

    def test_a_rebased_branch_sharing_a_unique_commit_is_the_same_work(self, repo: Path) -> None:
        _git(repo, "checkout", "-q", "work")
        (repo / "g.txt").write_text("y")
        _git(repo, "add", "g.txt")
        _git(repo, "commit", "-q", "-m", "second")
        _git(repo, "checkout", "-q", "main")
        _park(repo, "waiting on review")
        _backdate_first_park(repo, "work", _MAX_AGE + 1)
        # A new branch carrying the first commit of the work and a different second one,
        # with the first-parked tip no ancestor of it: only the shared commit relates them.
        first = _git(repo, "rev-parse", "work~1")
        _git(repo, "checkout", "-q", "-b", "rebased", first)
        (repo / "h.txt").write_text("z")
        _git(repo, "add", "h.txt")
        _git(repo, "commit", "-q", "-m", "different second")
        _git(repo, "checkout", "-q", "main")
        with pytest.raises(BranchParkExpired):
            _park(repo, "parking the rebase", name="rebased")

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
        assert park_history_for(repo, "other") is not None

    def test_no_limit_given_means_no_refusal(self, repo: Path) -> None:
        _park(repo, "waiting on review")
        _backdate_first_park(repo, "work", _MAX_AGE + 1)
        _park(repo, "a brand new reason", max_age=None)


def _age_work(repo: Path, name: str, days: int) -> None:
    _backdate_first_park(repo, name, days)


def _new_branch_off_main(repo: Path, name: str) -> None:
    _git(repo, "checkout", "-q", "-b", name, "main")
    (repo / f"{name}.txt").write_text(name)
    _git(repo, "add", f"{name}.txt")
    _git(repo, "commit", "-q", "-m", f"{name} work")
    _git(repo, "checkout", "-q", "main")


class TestMergedWorkDoesNotPoisonLaterBranches:
    """A park history relates to a branch only through commits main does not hold."""

    def test_new_branch_after_old_parked_work_merged_and_deleted(self, repo: Path) -> None:
        _park(repo, "waiting on review")
        _age_work(repo, "work", _MAX_AGE + 26)
        _git(repo, "merge", "-q", "--no-ff", "work", "-m", "merge work")
        _git(repo, "branch", "-D", "work")
        _new_branch_off_main(repo, "brandnew")
        _park(repo, "unrelated new work", name="brandnew")
        assert read_park_record(repo, "brandnew") is not None

    def test_record_only_park_of_an_unstarted_branch_poisons_nothing(self, repo: Path) -> None:
        _git(repo, "branch", "idle", "main")
        _park(repo, "later", name="idle")
        _age_work(repo, "idle", _MAX_AGE + 26)
        _git(repo, "commit", "-q", "--allow-empty", "-m", "more main")
        _new_branch_off_main(repo, "other")
        _park(repo, "unrelated", name="other")
        assert read_park_record(repo, "other") is not None

    def test_a_reused_branch_name_inherits_no_clock(self, repo: Path) -> None:
        _park(repo, "waiting on review")
        _age_work(repo, "work", _MAX_AGE + 26)
        _git(repo, "branch", "-D", "work")
        _new_branch_off_main(repo, "work")
        _park(repo, "unrelated work under an old name")
        record = read_park_record(repo, "work")
        assert record is not None
        assert not park_expired(record, _MAX_AGE, now=time.time())

    def test_a_reused_name_shows_no_expired_park_in_the_records(self, repo: Path) -> None:
        _park(repo, "waiting on review")
        _age_work(repo, "work", _MAX_AGE + 26)
        _git(repo, "branch", "-D", "work")
        _new_branch_off_main(repo, "work")
        # The reused branch carries a record written for it (a re-park under the name).
        _git(repo, "config", "branch.work.hooksDaemonParked", _git(repo, "rev-parse", "work"))
        _git(repo, "config", "branch.work.hooksDaemonParkedReason", "new")
        _git(repo, "config", "branch.work.hooksDaemonParkedAt", str(int(time.time())))
        _git(repo, "config", "branch.work.hooksDaemonParkedBy", "t")
        record = read_park_records(repo)["work"]
        assert park_expired(record, _MAX_AGE, now=time.time()) is False

    def test_a_merged_history_is_cleared_by_the_sweep_even_with_the_name_gone(
        self, repo: Path
    ) -> None:
        _park(repo, "waiting on review")
        _git(repo, "merge", "-q", "--no-ff", "work", "-m", "merge work")
        _git(repo, "branch", "-D", "work")
        announce_ended_parks(repo, max_age_days=_MAX_AGE)
        assert read_park_histories(repo) == {}

    def test_an_unmerged_history_survives_the_sweep(self, repo: Path) -> None:
        _park(repo, "waiting on review")
        _git(repo, "branch", "-D", "work")
        announce_ended_parks(repo, max_age_days=_MAX_AGE)
        assert read_park_histories(repo) != {}


class TestParkExpired:
    def _record(
        self,
        parked_at: int,
        first: int | None = None,
        paused: int = 0,
        blocked_at: int | None = None,
    ) -> ParkRecord:
        return ParkRecord("a" * 40, "why", parked_at, "me", first, paused, blocked_at)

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
        frozen = self._record(now, first=now - 20 * _DAY, blocked_at=now - 10 * _DAY)
        assert park_expired(frozen, _MAX_AGE, now=now) is False
        running = self._record(now, first=now - 20 * _DAY, blocked_at=now - 2 * _DAY)
        assert park_expired(running, _MAX_AGE, now=now) is True


class TestBlockPausesTheClock:
    def test_a_block_freezes_then_resumes_where_it_left_off(self, repo: Path) -> None:
        _park(repo, "waiting on review")
        _backdate_first_park(repo, "work", _MAX_AGE - 2)
        started = int(time.time()) - 10 * _DAY
        begin_park_block(repo, "work", now=started)
        record = read_park_record(repo, "work")
        assert record is not None and record.blocked_at == started
        assert park_expired(record, _MAX_AGE, now=time.time()) is False
        end_park_block(repo, "work", now=started + 8 * _DAY)
        resumed = read_park_record(repo, "work")
        assert resumed is not None
        assert (resumed.blocked_at, resumed.paused_seconds) == (None, 8 * _DAY)

    def test_the_paused_time_keeps_a_later_re_park_inside_the_total(self, repo: Path) -> None:
        _park(repo, "waiting on review")
        _backdate_first_park(repo, "work", _MAX_AGE + 5)
        now = int(time.time())
        begin_park_block(repo, "work", now=now - 10 * _DAY)
        end_park_block(repo, "work", now=now)
        _park(repo, "waiting on a second review")

    def test_ending_a_block_that_was_never_begun_changes_nothing(self, repo: Path) -> None:
        _park(repo, "waiting on review")
        end_park_block(repo, "work", now=time.time())
        history = park_history_for(repo, "work")
        assert history is not None and history.paused_seconds == 0


class TestRecordsSurviveAnnounce:
    def test_the_history_stays_when_the_branch_is_gone_but_not_merged(self, repo: Path) -> None:
        _park(repo, "waiting on review")
        _git(repo, "branch", "-D", "work")
        announce_ended_parks(repo, max_age_days=_MAX_AGE)
        assert park_history_for(repo, "work") is not None


class TestATrailerCommitParkKeepsTheClock:
    """A park that writes a trailer commit keeps the first park's clock (ported from Task 4.9)."""

    def _park_with_commit(self, repo: Path, reason: str) -> None:
        park_branch(
            repo, "work", reason=reason, remote="origin", push=False, max_age_days=_MAX_AGE
        )

    def test_a_trailer_re_park_with_a_new_reason_keeps_the_first_park_time(
        self, repo: Path
    ) -> None:
        self._park_with_commit(repo, "waiting on review")
        _backdate_first_park(repo, "work", 3)
        first = _first_at(repo, "work")
        self._park_with_commit(repo, "still waiting on review")
        assert _first_at(repo, "work") == first
        record = read_park_record(repo, "work")
        assert record is not None
        assert record.first_parked_at == first

    def test_a_re_park_after_new_commits_on_the_same_branch_keeps_the_clock(
        self, repo: Path
    ) -> None:
        self._park_with_commit(repo, "waiting on review")
        _backdate_first_park(repo, "work", 3)
        first = _first_at(repo, "work")
        later = _git(repo, "commit-tree", "-p", "work", "-m", "more work", "work^{tree}")
        _git(repo, "update-ref", "refs/heads/work", later)
        self._park_with_commit(repo, "waiting after more work")
        assert _first_at(repo, "work") == first

    def test_a_trailer_re_park_past_the_total_is_refused(self, repo: Path) -> None:
        self._park_with_commit(repo, "waiting on review")
        _backdate_first_park(repo, "work", _MAX_AGE + 1)
        with pytest.raises(BranchParkExpired):
            self._park_with_commit(repo, "a brand new reason")
