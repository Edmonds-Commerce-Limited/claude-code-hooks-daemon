"""Tests for unresolved review attempts (Plan 00620 review fix 3, F-BYPS F2).

A review that ends with no verdict (an unparseable reply, a damaged transcript, a
killed reviewer, a withdrawn verdict, or a review still running) is counted per vote
on the same WORK. Below ``MAX_UNRESOLVED_REVIEWS`` the requesting thread dispatches
the vote again; at it, vote 2 counts as keep and vote 3 runs, and a vote 3 that keeps
failing leaves the branch as open work. No vote is ever routed to a human
(Plan 00637 Phase 4, D6).

The count is DERIVED from the store (a dispatch with no verdict of its own) and
unioned with the ``failures/`` trace records, so a reviewer that never stopped
counts too. Every read fails closed.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchRejectConfig
from claude_code_hooks_daemon.core import branch_reject
from claude_code_hooks_daemon.core.branch_reject import (
    MAX_UNRESOLVED_REVIEWS,
    VOTE_DECIDE,
    VOTE_DEFEND,
    DispatchRecord,
    FailureRecord,
    RejectError,
    RejectRefusedError,
    RejectRequest,
    RejectRoute,
    RejectStore,
    compute_inventory,
    issue_requests,
    new_id,
    read_ledger,
    unresolved_attempts,
)
from claude_code_hooks_daemon.daemon.branch_safety import delete_branches
from tests.unit.core.test_branch_reject import (
    NOW,
    _git,
    _issue,
    _main_sha,
    _reviewer,
    _tip,
    config,
    repo,
    store,
)

__all__ = ["config", "repo", "store"]


def _route(repo: Path, store: RejectStore, config: BranchRejectConfig) -> RejectRoute:
    return RejectRoute(
        store=store,
        ledger_path=repo / config.ledger_path,
        config=config,
        now=NOW,
        default_ref="main",
    )


def _request(repo: Path, store: RejectStore, *, branch: str = "feat") -> RejectRequest:
    request = RejectRequest(
        nonce=new_id(),
        branch=branch,
        tip=_tip(repo, branch),
        default_sha=_main_sha(repo),
        inventory=compute_inventory(repo, branch, "main"),
        reviewers_required=1,
        prompt_sha256="b" * 64,
        created_at=NOW - 120,
    )
    store.write_request(request)
    return request


def _dispatched(repo: Path, store: RejectStore, *, branch: str = "feat") -> RejectRequest:
    """A request whose reviewer was dispatched and never produced a verdict."""
    request = _request(repo, store, branch=branch)
    store.write_dispatch(
        DispatchRecord(
            nonce=request.nonce, session_id="s1", tool_use_id="toolu_y", agent_id="killed"
        )
    )
    return request


def _failure(request: RejectRequest, reason: str = "unparseable-reply") -> FailureRecord:
    return FailureRecord(
        nonce=request.nonce,
        reason=reason,
        branch=request.branch,
        tip=request.tip,
        recorded_at=NOW - 60,
    )


def _count(repo: Path, store: RejectStore, branch: str = "feat") -> int:
    inventory = compute_inventory(repo, branch, "main")
    return unresolved_attempts(store, branch, _tip(repo, branch), inventory)


def _delete(repo: Path, route: RejectRoute) -> bool:
    report = delete_branches(repo, ["feat"], protected_ref="main", reject_route=route)
    return report.deleted == ("feat",)


class TestTheConstant:
    def test_two_unresolved_reviews_close_the_route(self) -> None:
        assert MAX_UNRESOLVED_REVIEWS == 2


class TestFailureRecords:
    def test_a_failure_round_trips(self, repo: Path, store: RejectStore) -> None:
        record = _failure(_request(repo, store))
        store.write_failure(record)
        assert store.failures() == [record]

    def test_a_second_failure_for_one_nonce_keeps_the_first(
        self, repo: Path, store: RejectStore
    ) -> None:
        request = _request(repo, store)
        store.write_failure(_failure(request, "reply-mismatch"))
        store.write_failure(_failure(request, "unparseable-reply"))
        assert [f.reason for f in store.failures()] == ["reply-mismatch"]

    def test_a_failure_not_named_by_its_nonce_raises(self, repo: Path, store: RejectStore) -> None:
        record = _failure(_request(repo, store))
        directory = store.root / "failures"
        directory.mkdir(parents=True)
        (directory / f"{new_id()}.json").write_text(
            json.dumps(record.to_dict(), sort_keys=True), encoding="utf-8"
        )
        with pytest.raises(RejectError, match="not named by its nonce"):
            store.failures()

    def test_a_damaged_failure_raises(self, store: RejectStore) -> None:
        directory = store.root / "failures"
        directory.mkdir(parents=True)
        (directory / f"{new_id()}.json").write_text("{half", encoding="utf-8")
        with pytest.raises(RejectError):
            store.failures()


class TestDispatchListing:
    def test_dispatches_are_listed(self, repo: Path, store: RejectStore) -> None:
        request = _dispatched(repo, store)
        assert [d.nonce for d in store.dispatches()] == [request.nonce]

    def test_a_dispatch_not_named_by_its_nonce_raises(self, repo: Path, store: RejectStore) -> None:
        request = _dispatched(repo, store)
        original = store.root / "dispatches" / f"{request.nonce}.json"
        original.rename(original.with_name(f"{new_id()}.json"))
        with pytest.raises(RejectError, match="not named by its nonce"):
            store.dispatches()

    def test_a_damaged_dispatch_raises(self, repo: Path, store: RejectStore) -> None:
        request = _dispatched(repo, store)
        (store.root / "dispatches" / f"{request.nonce}.json").write_text("[", encoding="utf-8")
        with pytest.raises(RejectError):
            store.dispatches()


class TestUnresolvedAttempts:
    def test_nothing_on_file_is_zero(self, repo: Path, store: RejectStore) -> None:
        assert _count(repo, store) == 0

    def test_a_request_never_dispatched_does_not_count(
        self, repo: Path, store: RejectStore
    ) -> None:
        _request(repo, store)
        assert _count(repo, store) == 0

    def test_a_dispatch_with_its_verdict_does_not_count(
        self, repo: Path, store: RejectStore
    ) -> None:
        _issue(repo, store)
        assert _count(repo, store) == 0

    def test_a_dispatch_with_no_stop_counts(self, repo: Path, store: RejectStore) -> None:
        """A killed reviewer, or one still running: no stop, no verdict."""
        _dispatched(repo, store)
        assert _count(repo, store) == 1

    def test_a_withdrawn_verdict_counts(self, repo: Path, store: RejectStore) -> None:
        verdict = _issue(repo, store)
        store.withdraw_verdict(verdict.verdict_id)
        assert _count(repo, store) == 1

    def test_a_failure_and_its_dispatch_count_once(self, repo: Path, store: RejectStore) -> None:
        store.write_failure(_failure(_dispatched(repo, store)))
        assert _count(repo, store) == 1

    def test_a_failure_counts_even_beside_a_verdict_file(
        self, repo: Path, store: RejectStore
    ) -> None:
        verdict = _issue(repo, store)
        request = store.read_request(verdict.nonce)
        assert request is not None
        store.write_failure(_failure(request))
        assert _count(repo, store) == 1

    def test_a_verdict_that_is_not_the_requests_own_does_not_resolve_it(
        self, repo: Path, store: RejectStore
    ) -> None:
        verdict = _issue(repo, store)
        store.write_verdict(replace(verdict, branch="elsewhere"))
        assert _count(repo, store) == 1

    def test_unrelated_work_does_not_count(self, repo: Path, store: RejectStore) -> None:
        _git(repo, "switch", "-q", "-c", "other")
        (repo / "other.py").write_text("z = 3\n", encoding="utf-8")
        _git(repo, "add", "other.py")
        _git(repo, "commit", "-q", "-m", "other work")
        _git(repo, "switch", "-q", "main")
        _dispatched(repo, store, branch="other")
        assert _count(repo, store) == 0

    def test_an_empty_commit_and_a_rename_do_not_reset_the_count(
        self, repo: Path, store: RejectStore
    ) -> None:
        old_tip = _tip(repo)
        _dispatched(repo, store)
        _git(repo, "branch", "-m", "feat", "renamed")
        _git(repo, "switch", "-q", "renamed")
        _git(repo, "commit", "-q", "--allow-empty", "-m", "nothing")
        _git(repo, "switch", "-q", "main")
        assert _tip(repo, "renamed") != old_tip
        assert _count(repo, store, "renamed") == 1

    def test_a_dispatch_whose_request_is_missing_raises(
        self, repo: Path, store: RejectStore
    ) -> None:
        request = _dispatched(repo, store)
        (store.root / "requests" / f"{request.nonce}.json").unlink()
        with pytest.raises(RejectError, match="no request"):
            _count(repo, store)

    def test_a_request_not_named_by_its_nonce_raises(self, repo: Path, store: RejectStore) -> None:
        request = _dispatched(repo, store)
        other = replace(request, nonce=new_id())
        (store.root / "requests" / f"{request.nonce}.json").write_text(
            json.dumps(other.to_dict(), sort_keys=True), encoding="utf-8"
        )
        with pytest.raises(RejectError, match="not named by its nonce"):
            _count(repo, store)

    def test_a_failure_whose_request_is_missing_raises(
        self, repo: Path, store: RejectStore
    ) -> None:
        request = _request(repo, store)
        store.write_failure(_failure(request))
        (store.root / "requests" / f"{request.nonce}.json").unlink()
        with pytest.raises(RejectError, match="no request"):
            _count(repo, store)

    def test_a_damaged_verdict_raises(self, repo: Path, store: RejectStore) -> None:
        verdict = _issue(repo, store)
        (store.root / "verdicts" / f"{verdict.verdict_id}.json").write_text("{", encoding="utf-8")
        with pytest.raises(RejectError):
            _count(repo, store)


class TestPerVoteCount:
    def test_a_vote_filter_counts_only_that_votes_requests(
        self, repo: Path, store: RejectStore
    ) -> None:
        _dispatched(repo, store)
        inventory = compute_inventory(repo, "feat", "main")
        tip = _tip(repo)
        assert unresolved_attempts(store, "feat", tip, inventory, vote=VOTE_DEFEND) == 1
        assert unresolved_attempts(store, "feat", tip, inventory, vote=VOTE_DECIDE) == 0


class TestIssueRequests:
    def test_a_failed_defender_is_dispatched_again_then_vote_three_runs(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        route = _route(repo, store, config)
        for attempt in range(MAX_UNRESOLVED_REVIEWS):
            (issued,) = issue_requests(repo, "feat", route, reasons="superseded by the rewrite")
            assert issued.request.vote == VOTE_DEFEND
            store.write_dispatch(
                DispatchRecord(issued.request.nonce, "s1", f"t{attempt}", f"a{attempt}")
            )
            store.write_failure(_failure(issued.request))
        (decider,) = issue_requests(repo, "feat", route, reasons="superseded by the rewrite")
        assert decider.request.vote == VOTE_DECIDE
        assert decider.request.answers == ""
        assert "counts as keep" in decider.prompt

    def test_a_dispatch_with_no_stop_is_dispatched_again_alone(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        _dispatched(repo, store)
        route = _route(repo, store, config)
        (issued,) = issue_requests(repo, "feat", route, reasons="superseded by the rewrite")
        assert (issued.request.vote, issued.request.reviewers_required) == (VOTE_DEFEND, 1)


class TestApproval:
    def test_a_concession_deletes_whatever_attempts_failed_beside_it(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        _issue(repo, store, reviewer=_reviewer("first"))
        _dispatched(repo, store)
        _dispatched(repo, store)
        route = _route(repo, store, config)
        assert _delete(repo, route)
        assert [line.branch for line in read_ledger(route.ledger_path)] == ["feat"]

    def test_no_verdict_at_all_refuses_without_asking_a_human(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        _dispatched(repo, store)
        _dispatched(repo, store)
        route = _route(repo, store, config)
        with pytest.raises(RejectRefusedError) as refused:
            branch_reject.approve_removal(repo, "feat", _tip(repo), route, default_ref="main")
        assert "human" not in str(refused.value)
        assert not _delete(repo, route)
