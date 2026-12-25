"""The route a refusal of ``delete-branch`` names is one its command accepts (GitHub #1123).

One row for each state in which a verdict, or the lack of one, refuses the delete.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchRejectConfig
from claude_code_hooks_daemon.core.branch_reject import (
    DECISION_COMPLETE,
    DispatchRecord,
    RejectRefusedError,
    RejectRoute,
    RejectStore,
    Verdict,
    issue_requests,
    record_removal,
)
from tests.unit.core.test_branch_reject import (
    DAY,
    NOW,
    REASONS,
    _issue,
    _reviewer,
    config,
    repo,
    store,
)
from tests.unit.core.test_branch_reject_decider import _approve, _decide, _keep, _route

__all__ = ["config", "repo", "store"]

State = Callable[[Path, RejectStore, RejectRoute], RejectRoute]


def _expired_concession(repo: Path, store: RejectStore, route: RejectRoute) -> RejectRoute:
    _issue(repo, store)
    return replace(route, now=NOW + 2 * DAY)


def _used_concession(repo: Path, store: RejectStore, route: RejectRoute) -> RejectRoute:
    _issue(repo, store)
    record_removal(_approve(repo, route), route)
    return replace(route, now=NOW + 60)


def _kept(repo: Path, store: RejectStore, route: RejectRoute) -> RejectRoute:
    _keep(repo, store)
    return route


def _expired_remove(repo: Path, store: RejectStore, route: RejectRoute) -> RejectRoute:
    _decide(repo, store, _keep(repo, store))
    return replace(route, now=NOW + 2 * DAY)


def _used_remove(repo: Path, store: RejectStore, route: RejectRoute) -> RejectRoute:
    _decide(repo, store, _keep(repo, store))
    record_removal(_approve(repo, route), route)
    return replace(route, now=NOW + 60)


def _decided_complete(repo: Path, store: RejectStore, route: RejectRoute) -> RejectRoute:
    _decide(repo, store, _keep(repo, store), decision=DECISION_COMPLETE)
    return route


def _failed_twice(store: RejectStore, answered: Verdict, digit: str) -> None:
    """Two more reviews like the one that gave ``answered``, both ended with no verdict."""
    request = store.read_request(answered.nonce)
    assert request is not None
    for number in range(2):
        nonce = f"{digit}{number}" * 16
        store.write_request(replace(request, nonce=nonce))
        reviewer = _reviewer(f"gone-{digit}-{number}")
        store.write_dispatch(
            DispatchRecord(nonce, reviewer.session_id, f"toolu_{number}", reviewer.agent_id)
        )
        store.mark_stop(nonce)


def _decider_failed_twice(repo: Path, store: RejectStore, route: RejectRoute) -> RejectRoute:
    """A defender may still concede, although vote 3 is at its limit."""
    _failed_twice(store, _decide(repo, store, _keep(repo, store)), "1")
    return replace(route, now=NOW + 2 * DAY)


def _both_votes_failed_twice(repo: Path, store: RejectStore, route: RejectRoute) -> RejectRoute:
    keep = _keep(repo, store)
    _failed_twice(store, keep, "2")
    _failed_twice(store, _decide(repo, store, keep), "1")
    return replace(route, now=NOW + 2 * DAY)


@pytest.mark.parametrize(
    ("state", "votes_again"),
    [
        (_expired_concession, True),
        (_used_concession, True),
        (_kept, True),
        (_expired_remove, True),
        (_used_remove, True),
        (_decided_complete, False),
        (_decider_failed_twice, True),
        (_both_votes_failed_twice, False),
    ],
)
def test_the_request_is_named_exactly_when_it_is_accepted(
    repo: Path, store: RejectStore, config: BranchRejectConfig, state: State, votes_again: bool
) -> None:
    route = state(repo, store, _route(repo, store, config))
    with pytest.raises(RejectRefusedError) as refused:
        _approve(repo, route)
    said = str(refused.value)

    assert ("branch-reject request" in said) is votes_again
    if votes_again:
        assert issue_requests(repo, "feat", route, reasons=REASONS)
    else:
        assert "finish" in said
        with pytest.raises(RejectRefusedError, match="finish"):
            issue_requests(repo, "feat", route, reasons=REASONS)
