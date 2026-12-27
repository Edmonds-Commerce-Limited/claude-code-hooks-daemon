"""Decider runs that ended with no answer close the vote for some days, not for ever.

Two of them close vote 3 for the work. They lapse together, as many days after the later one as
a ``complete`` stands, and two new runs are allowed; a given decision never lapses that way.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchRejectConfig
from claude_code_hooks_daemon.core.branch_reject import (
    VOTE_DECIDE,
    DispatchRecord,
    RejectRefusedError,
    RejectRoute,
    RejectStore,
    issue_requests,
)
from tests.unit.core.test_branch_reject import DAY, REASONS, config, repo, store
from tests.unit.core.test_branch_reject_decider import _decide, _keep, _route

__all__ = ["config", "repo", "store"]


@pytest.fixture
def route(repo: Path, store: RejectStore, config: BranchRejectConfig) -> RejectRoute:
    """The route of a branch whose defender argued keep, so every request is for a decider."""
    _keep(repo, store)
    return _route(repo, store, config)


def _at(route: RejectRoute, days: float) -> RejectRoute:
    return replace(route, now=route.now + days * DAY)


def _ask(repo: Path, route: RejectRoute) -> str:
    (issued,) = issue_requests(repo, "feat", route, reasons=REASONS)
    assert issued.request.vote == VOTE_DECIDE
    return issued.request.nonce


def _lost(repo: Path, route: RejectRoute) -> None:
    """A decider that is dispatched and stops with no answer."""
    nonce = _ask(repo, route)
    route.store.write_dispatch(DispatchRecord(nonce, "s1", f"toolu_{nonce}", f"agent_{nonce}"))
    assert route.store.mark_stop(nonce)


def _refusal(repo: Path, route: RejectRoute) -> str:
    with pytest.raises(RejectRefusedError, match="with no verdict 2 times") as refused:
        _ask(repo, route)
    return str(refused.value)


def test_they_lapse_after_the_later_one_and_the_refusal_names_that_day(
    repo: Path, route: RejectRoute
) -> None:
    days = route.completion_days
    _lost(repo, route)
    _lost(repo, _at(route, 3))
    closed = _refusal(repo, _at(route, 4))
    assert _refusal(repo, _at(route, 3 + days - 0.01)) == closed
    assert "ask again from" in closed
    _ask(repo, _at(route, 3 + days))


def test_every_period_allows_two_and_no_more(repo: Path, route: RejectRoute) -> None:
    days = route.completion_days
    for period in range(3):
        start = _at(route, period * (days + 1))
        _lost(repo, start)
        _lost(repo, _at(start, 1))
        _refusal(repo, _at(start, 2))


def test_a_decider_that_never_stopped_counts_from_its_request(
    repo: Path, route: RejectRoute
) -> None:
    """Its failure is recorded only when the next request replaces it."""
    days = route.completion_days
    for at in (0, 2):
        nonce = _ask(repo, _at(route, at))
        route.store.write_dispatch(DispatchRecord(nonce, "s1", f"toolu_{at}", f"agent_{at}"))
    later = _at(route, 2 + days)
    _lost(repo, later)
    _lost(repo, _at(later, 1))
    _refusal(repo, _at(later, 2))


@pytest.mark.parametrize("decision", ["complete", "remove"])
def test_a_given_decision_is_not_reopened_by_it(
    repo: Path, store: RejectStore, config: BranchRejectConfig, decision: str
) -> None:
    keep = _keep(repo, store)
    route = _route(repo, store, config)
    _lost(repo, _at(route, -1))
    _decide(repo, store, keep, decision=decision)
    with pytest.raises(RejectRefusedError, match=f"answered {decision}"):
        _ask(repo, _at(route, 0.1))


def test_a_run_still_in_flight_is_not_opened_again_by_the_lapse(
    repo: Path, store: RejectStore, config: BranchRejectConfig
) -> None:
    """Its request still waits for the answer, however short the days are."""
    waits = config.model_copy(update={"verdict_lifetime_hours": 72})
    _keep(repo, store)
    route = replace(_route(repo, store, waits), completion_days=1)
    _lost(repo, route)
    nonce = _ask(repo, route)
    store.write_dispatch(DispatchRecord(nonce, "s1", "toolu_running", "running"))
    with pytest.raises(RejectRefusedError, match="has not stopped"):
        _ask(repo, _at(route, 2))
    assert not store.stopped(nonce)
