"""A vote-3 ``remove`` that no delete can use opens a new vote on its tip (GitHub #1123).

``branch-reject request`` refused because vote 3 had answered ``remove``, and ``delete-branch``
refused that same answer because it had expired, was used, or no longer matched the inventory.
Each named the other. The vote is closed only while ``delete-branch`` can act on the answer.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchRejectConfig
from claude_code_hooks_daemon.core.branch_reject import (
    DECISION_COMPLETE,
    DECISION_KEEP,
    VOTE_DECIDE,
    VOTE_DEFEND,
    DispatchRecord,
    IssuedRequest,
    RejectRefusedError,
    RejectRoute,
    RejectStore,
    Verdict,
    issue_requests,
    record_git_refusal,
    record_removal,
)
from tests.unit.core.test_branch_reject import (
    DAY,
    NOW,
    REASONS,
    _commit,
    _git,
    _items,
    _reviewer,
    _tip,
    config,
    repo,
    store,
)
from tests.unit.core.test_branch_reject_decider import (
    DECIDER_REASON,
    _approve,
    _decide,
    _keep,
    _route,
)

__all__ = ["config", "repo", "store"]


def _expired(repo: Path, route: RejectRoute) -> RejectRoute:
    """Two days on: the verdict's lifetime is over."""
    return replace(route, now=NOW + 2 * DAY)


def _used(repo: Path, route: RejectRoute) -> RejectRoute:
    """The verdict removed the branch, which is at the same tip again."""
    record_removal(_approve(repo, route), route)
    return replace(route, now=NOW + 60)


def _refused_by_git(repo: Path, route: RejectRoute) -> RejectRoute:
    """The verdict was used and git then refused the delete."""
    record_git_refusal(record_removal(_approve(repo, route), route), "cannot lock ref", route)
    return replace(route, now=NOW + 60)


def _inventory_changed(repo: Path, route: RejectRoute) -> RejectRoute:
    """The default branch gained one of the branch's files, so the inventory is another."""
    _git(repo, "merge", "-q", "--no-ff", "-m", "part of it", f"{_tip(repo)}~1")
    return route


SPENT: dict[str, Callable[[Path, RejectRoute], RejectRoute]] = {
    "expired": _expired,
    "used": _used,
    "refused by git": _refused_by_git,
    "inventory changed": _inventory_changed,
}


@pytest.fixture
def two_commits(repo: Path) -> None:
    """A second commit on ``feat``, so that a part of its work can land."""
    _git(repo, "switch", "-q", "feat")
    _commit(repo, "src/more.py", "y = 2\n", "more")
    _git(repo, "switch", "-q", "main")


def _answer(
    store: RejectStore, issued: IssuedRequest, *, overall: str, agent: str, at: float
) -> Verdict:
    """The dispatch of an issued request and its reviewer's verdict."""
    request = issued.request
    reviewer = _reviewer(agent)
    store.write_dispatch(
        DispatchRecord(request.nonce, reviewer.session_id, f"toolu_{agent}", reviewer.agent_id)
    )
    decides = request.vote == VOTE_DECIDE
    verdict = Verdict(
        verdict_id=request.nonce,
        nonce=request.nonce,
        branch=request.branch,
        tip=request.tip,
        default_sha=request.default_sha,
        inventory=request.inventory,
        items=() if decides else _items(request.inventory, overall),
        overall=overall,
        issued_at=at,
        reviewer=reviewer,
        vote=request.vote,
        reason=DECIDER_REASON if decides else "",
    )
    store.write_verdict(verdict)
    return verdict


@pytest.mark.usefixtures("two_commits")
class TestASpentRemoveOpensANewVote:
    @pytest.fixture(params=sorted(SPENT))
    def spent(
        self,
        request: pytest.FixtureRequest,
        two_commits: None,
        repo: Path,
        store: RejectStore,
        config: BranchRejectConfig,
    ) -> RejectRoute:
        _decide(repo, store, _keep(repo, store))
        return SPENT[request.param](repo, _route(repo, store, config))

    def test_the_two_commands_name_the_same_route(self, repo: Path, spent: RejectRoute) -> None:
        with pytest.raises(RejectRefusedError, match="branch-reject request"):
            _approve(repo, spent)
        (issued,) = issue_requests(repo, "feat", spent, reasons=REASONS)
        assert issued.request.vote == VOTE_DEFEND

    def test_the_old_decision_is_quoted(self, repo: Path, spent: RejectRoute) -> None:
        (issued,) = issue_requests(repo, "feat", spent, reasons=REASONS)
        assert "vote 3 answered remove" in issued.prompt
        assert DECIDER_REASON in issued.prompt

    def test_the_new_round_runs_to_its_own_decision(
        self, repo: Path, store: RejectStore, spent: RejectRoute
    ) -> None:
        (defence,) = issue_requests(repo, "feat", spent, reasons=REASONS)
        later = replace(spent, now=spent.now + 60)
        _answer(store, defence, overall=DECISION_KEEP, agent="defender-2", at=later.now)
        later = replace(later, now=later.now + 60)
        (decider,) = issue_requests(repo, "feat", later, reasons=REASONS)
        assert decider.request.vote == VOTE_DECIDE
        later = replace(later, now=later.now + 60)
        verdict = _answer(store, decider, overall="remove", agent="decider-2", at=later.now)
        assert _approve(repo, later).verdicts == (verdict,)

    def test_a_complete_of_the_new_round_is_final(
        self, repo: Path, store: RejectStore, spent: RejectRoute
    ) -> None:
        (defence,) = issue_requests(repo, "feat", spent, reasons=REASONS)
        _answer(store, defence, overall=DECISION_KEEP, agent="defender-2", at=spent.now + 60)
        later = replace(spent, now=spent.now + 120)
        (decider,) = issue_requests(repo, "feat", later, reasons=REASONS)
        _answer(store, decider, overall=DECISION_COMPLETE, agent="decider-2", at=later.now + 60)
        for days in (1, 9):
            at = replace(later, now=later.now + days * DAY)
            with pytest.raises(RejectRefusedError, match="final"):
                _approve(repo, at)
            with pytest.raises(RejectRefusedError, match="final"):
                issue_requests(repo, "feat", at, reasons=REASONS)


class TestTheLimitsOfTheOldRoundStillCount:
    def test_reviews_that_ended_with_no_verdict_are_counted_over_every_round(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        route = _route(repo, store, config, now=NOW - 7200)
        for number in range(2):
            (issued,) = issue_requests(repo, "feat", route, reasons=REASONS)
            nonce = issued.request.nonce
            store.write_dispatch(DispatchRecord(nonce, "s1", f"toolu_{number}", f"gone-{number}"))
            store.mark_stop(nonce)
        (decider,) = issue_requests(repo, "feat", route, reasons=REASONS)
        _answer(store, decider, overall="remove", agent="decider", at=NOW - 3600)

        again = replace(route, now=NOW + 2 * DAY)
        (issued,) = issue_requests(repo, "feat", again, reasons=REASONS)
        assert issued.request.vote == VOTE_DECIDE


class TestAUsableRemoveKeepsTheVoteClosed:
    def test_no_new_vote_opens(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        decider = _decide(repo, store, _keep(repo, store))
        route = _route(repo, store, config)
        with pytest.raises(RejectRefusedError, match="run delete-branch"):
            issue_requests(repo, "feat", route, reasons=REASONS)
        assert _approve(repo, route).verdicts == (decider,)

    def test_a_used_one_deletes_nothing_a_second_time(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        _decide(repo, store, _keep(repo, store))
        used = _used(repo, _route(repo, store, config))
        issue_requests(repo, "feat", used, reasons=REASONS)
        with pytest.raises(RejectRefusedError):
            _approve(repo, used)


class TestABranchThatCameBack:
    def test_the_refusal_names_the_earlier_removal_and_its_date(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        _decide(repo, store, _keep(repo, store))
        used = _used(repo, _route(repo, store, config))
        with pytest.raises(RejectRefusedError) as refused:
            _approve(repo, used)
        said = str(refused.value)
        assert "was removed at this tip on 2027-01-15" in said
        assert "is there again" in said

    def test_a_delete_git_refused_is_not_called_a_removal(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        _decide(repo, store, _keep(repo, store))
        refused_by_git = _refused_by_git(repo, _route(repo, store, config))
        with pytest.raises(RejectRefusedError) as refused:
            _approve(repo, refused_by_git)
        assert "was removed at this tip" not in str(refused.value)
