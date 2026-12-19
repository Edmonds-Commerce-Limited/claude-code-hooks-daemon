"""Tests for filing a branch for the removal vote and the seat rule of the request (Plan 00665)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_removal_request as removal
from claude_code_hooks_daemon.core.branch_park import _write_park_commit
from claude_code_hooks_daemon.core.branch_records import CREATOR_KEY
from claude_code_hooks_daemon.core.branch_reject import RejectStore, main_checkout
from claude_code_hooks_daemon.utils.teamchat_seat import (
    ProbeReason,
    RoleKind,
    SeatContext,
    SeatState,
    TeamSeat,
)


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout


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
    return root


def _unmerged(repo: Path, name: str) -> None:
    _git(repo, "switch", "-q", "-c", name)
    (repo / f"{name}.txt").write_text("work\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", f"work {name}")
    _git(repo, "switch", "-q", "main")


def _seat(role: str | None, *teams: str) -> SeatContext:
    kind = RoleKind.DECLARED if role else RoleKind.UNKNOWN
    seats = tuple(TeamSeat(team, kind, role or "") for team in teams or ("t",))
    return SeatContext(SeatState.RESOLVED, ProbeReason.RESOLVED, seats)


class TestFileRemoval:
    def test_files_a_request_and_deletes_nothing(self, repo: Path) -> None:
        _unmerged(repo, "work")
        tip = _git(repo, "rev-parse", "work").strip()
        filed = removal.file_removal(repo, BranchesConfig(), "work")
        assert filed.already_filed is False
        assert len(filed.nonces) == 1
        store = RejectStore(main_checkout(repo) / BranchesConfig().reject.state_dir)
        (request,) = store.requests()
        assert (request.branch, request.tip, request.nonce) == ("work", tip, filed.nonces[0])
        assert _git(repo, "rev-parse", "work").strip() == tip
        assert _git(repo, "ls-remote", "--heads", "origin", "work").strip() == ""

    def test_the_branch_held_by_its_worktree_is_filed(self, repo: Path, tmp_path: Path) -> None:
        _unmerged(repo, "work")
        _git(repo, "worktree", "add", "-q", str(tmp_path / "wt"), "work")
        assert removal.file_removal(repo, BranchesConfig(), "work").nonces

    def test_the_same_tip_is_not_filed_twice(self, repo: Path) -> None:
        _unmerged(repo, "work")
        first = removal.file_removal(repo, BranchesConfig(), "work")
        again = removal.file_removal(repo, BranchesConfig(), "work")
        assert again.already_filed is True
        assert again.nonces == first.nonces
        store = RejectStore(main_checkout(repo) / BranchesConfig().reject.state_dir)
        assert len(store.requests()) == 1

    def test_a_merged_branch_needs_no_vote(self, repo: Path) -> None:
        _git(repo, "branch", "done", "main")
        with pytest.raises(removal.RemovalNotFiled, match="proven"):
            removal.file_removal(repo, BranchesConfig(), "done")

    def _merged_with_empty_top(self, repo: Path, name: str, *, park: bool) -> None:
        _unmerged(repo, name)
        _git(repo, "merge", "-q", "--ff-only", name)
        _git(repo, "push", "-q", "origin", "main")
        _git(repo, "switch", "-q", name)
        if park:
            tip = _git(repo, "rev-parse", "HEAD").strip()
            marker = _write_park_commit(repo, tip, "waiting on review", clear=False)
            _git(repo, "reset", "-q", "--soft", marker)
        else:
            _git(repo, "commit", "-q", "--allow-empty", "-m", "nothing")
        _git(repo, "switch", "-q", "main")

    @pytest.mark.parametrize("park", [True, False])
    def test_empty_commits_over_merged_work_are_proven_and_never_filed(
        self, repo: Path, park: bool
    ) -> None:
        self._merged_with_empty_top(repo, "done", park=park)
        with pytest.raises(removal.RemovalNotFiled, match="proven"):
            removal.file_removal(repo, BranchesConfig(), "done")
        store = RejectStore(main_checkout(repo) / BranchesConfig().reject.state_dir)
        assert store.requests() == []

    def test_a_park_marker_over_unique_work_files_only_the_unique_commit(self, repo: Path) -> None:
        _unmerged(repo, "work")
        unique = _git(repo, "rev-parse", "work").strip()
        marker = _write_park_commit(repo, unique, "waiting on review", clear=False)
        _git(repo, "update-ref", "refs/heads/work", marker)
        removal.file_removal(repo, BranchesConfig(), "work")
        store = RejectStore(main_checkout(repo) / BranchesConfig().reject.state_dir)
        (request,) = store.requests()
        assert request.tip == marker
        assert request.inventory.commits == (unique,)

    def test_a_protected_branch_is_refused(self, repo: Path) -> None:
        with pytest.raises(removal.RemovalNotFiled):
            removal.file_removal(repo, BranchesConfig(), "main")

    def test_an_absent_branch_is_refused(self, repo: Path) -> None:
        with pytest.raises(removal.RemovalNotFiled):
            removal.file_removal(repo, BranchesConfig(), "ghost")


class TestRequesterRefusal:
    def _creator(self, repo: Path, name: str, who: str) -> None:
        _git(repo, "branch", name)
        _git(repo, "config", f"branch.{name}.{CREATOR_KEY}", who)

    def test_no_team_means_no_seat_rule(self, repo: Path) -> None:
        absent = SeatContext.absent(ProbeReason.NO_RUNTIME_SIGNAL)
        assert removal.requester_refusal(repo, "b", session_id="s1", seat=absent) is None

    def test_the_coordinator_may_request_any_branch(self, repo: Path) -> None:
        self._creator(repo, "b", "other:a9")
        seat = _seat("coordinator")
        assert removal.requester_refusal(repo, "b", session_id="s1", seat=seat) is None

    def test_a_worker_may_request_its_own_or_its_sub_agents_branch(self, repo: Path) -> None:
        self._creator(repo, "b", "s1:a9")
        seat = _seat("worker")
        assert removal.requester_refusal(repo, "b", session_id="s1", seat=seat) is None

    def test_a_worker_may_not_request_another_seats_branch(self, repo: Path) -> None:
        self._creator(repo, "b", "other:a9")
        refusal = removal.requester_refusal(repo, "b", session_id="s1", seat=_seat("worker"))
        assert refusal is not None
        assert "worker seat may request" in refusal
        assert "retry" not in refusal

    def test_a_worker_may_request_a_branch_with_no_creator_record(self, repo: Path) -> None:
        """#764 decision B: a branch nobody recorded is anyone's to send to the vote."""
        _git(repo, "branch", "b")
        assert removal.requester_refusal(repo, "b", session_id="s1", seat=_seat("worker")) is None

    def test_a_worker_may_request_a_remote_only_branch_with_no_record(self, repo: Path) -> None:
        """The record lives with the local branch, so a remote-only branch has none."""
        head = _git(repo, "rev-parse", "HEAD").strip()
        _git(repo, "update-ref", "refs/remotes/origin/gone", head)
        assert (
            removal.requester_refusal(repo, "gone", session_id="s1", seat=_seat("worker")) is None
        )

    def test_a_worker_with_no_session_may_request_an_unrecorded_branch(self, repo: Path) -> None:
        _git(repo, "branch", "b")
        assert removal.requester_refusal(repo, "b", session_id="", seat=_seat("worker")) is None

    def test_a_worker_with_no_session_may_not_request_a_recorded_branch(self, repo: Path) -> None:
        self._creator(repo, "b", "other:a9")
        assert removal.requester_refusal(repo, "b", session_id="", seat=_seat("worker"))

    def test_a_probe_with_no_answer_says_retry(self, repo: Path) -> None:
        seat = SeatContext.unresolved(ProbeReason.COMMAND_TIMEOUT)
        refusal = removal.requester_refusal(repo, "b", session_id="s1", seat=seat)
        assert refusal == "could not determine the seat, retry"

    def test_a_probe_that_never_resolved_says_retry(self, repo: Path) -> None:
        seat = SeatContext.absent(ProbeReason.TEAM_UNCONFIRMED)
        refusal = removal.requester_refusal(repo, "b", session_id="s1", seat=seat)
        assert refusal == "could not determine the seat, retry"

    def test_an_unreadable_role_says_retry(self, repo: Path) -> None:
        refusal = removal.requester_refusal(repo, "b", session_id="s1", seat=_seat(None))
        assert refusal == "could not determine the seat, retry"

    def test_one_coordinator_team_is_enough(self, repo: Path) -> None:
        seat = SeatContext(
            SeatState.RESOLVED,
            ProbeReason.RESOLVED,
            (
                TeamSeat("a", RoleKind.DECLARED, "worker"),
                TeamSeat("b", RoleKind.DECLARED, "coordinator"),
            ),
        )
        assert removal.requester_refusal(repo, "x", session_id="s1", seat=seat) is None

    def test_an_unreadable_creator_record_says_retry(self, repo: Path, tmp_path: Path) -> None:
        refusal = removal.requester_refusal(
            tmp_path / "missing", "b", session_id="s1", seat=_seat("worker")
        )
        assert refusal is not None
        assert refusal.endswith("retry")
