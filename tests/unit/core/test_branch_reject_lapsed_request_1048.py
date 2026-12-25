"""A vote-3 request nobody can answer any more never holds its tip for ever (GitHub #1048).

One decider decides a tip, so a second request waits for the first. A request whose prompt was
never dispatched has no decider, so a new one replaces it; one whose decider was dispatched and
never stopped lapses after ``verdict_lifetime_hours``. Either way the old one can never answer.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchRejectConfig
from claude_code_hooks_daemon.core import branch_reject
from claude_code_hooks_daemon.core.branch_reject import (
    FAILURE_LAPSED_REQUEST,
    VOTE_DECIDE,
    DispatchCall,
    DispatchRecord,
    IssuedRequest,
    RejectRefusedError,
    RejectRoute,
    RejectStore,
    admit_dispatch,
    dispatch_problems,
    issue_requests,
)
from claude_code_hooks_daemon.core.branch_reject_markers import DECIDER_AGENT_TYPE
from tests.unit.core.test_branch_reject import DAY, REASONS, config, repo, store
from tests.unit.core.test_branch_reject_decider import _approve, _decide, _keep, _route

__all__ = ["config", "repo", "store"]


def _request(repo: Path, route: RejectRoute) -> IssuedRequest:
    (issued,) = issue_requests(repo, "feat", route, reasons=REASONS)
    assert issued.request.vote == VOTE_DECIDE
    return issued


def _dispatched(store: RejectStore, issued: IssuedRequest, agent: str = "decider") -> None:
    store.write_dispatch(DispatchRecord(issued.request.nonce, "s1", f"toolu_{agent}", agent))


def _call(prompt: str, lapsed_until: float = 0.0) -> DispatchCall:
    return DispatchCall(
        session_id="s1",
        tool_use_id="toolu_1",
        subagent_type=DECIDER_AGENT_TYPE,
        prompt=prompt,
        predicted_family="opus",
        resume=False,
        definition_current=True,
        lapsed_until=lapsed_until,
    )


def test_a_request_never_dispatched_is_replaced(
    repo: Path, store: RejectStore, config: BranchRejectConfig
) -> None:
    _keep(repo, store)
    route = _route(repo, store, config)
    first = _request(repo, route)
    assert dispatch_problems(_call(first.prompt), store) == []

    second = _request(repo, route)

    assert dispatch_problems(_call(second.prompt), store) == []
    (problem,) = dispatch_problems(_call(first.prompt), store)
    assert "newer request" in problem
    # It ran no review, so it is no attempt that ended with no verdict.
    assert store.failures() == []


def test_a_decider_that_runs_still_holds_the_tip_and_the_refusal_says_until_when(
    repo: Path, store: RejectStore, config: BranchRejectConfig
) -> None:
    _keep(repo, store)
    route = _route(repo, store, config)
    first = _request(repo, route)
    _dispatched(store, first)
    later = replace(route, now=route.now + DAY - 1)

    with pytest.raises(RejectRefusedError, match="has not stopped") as refused:
        issue_requests(repo, "feat", later, reasons=REASONS)

    assert "lapses on" in str(refused.value)
    assert not store.stopped(first.request.nonce)


def test_a_decider_that_never_stopped_lapses(
    repo: Path, store: RejectStore, config: BranchRejectConfig
) -> None:
    _keep(repo, store)
    route = _route(repo, store, config)
    first = _request(repo, route)
    _dispatched(store, first)

    second = _request(repo, replace(route, now=route.now + DAY))

    assert second.request.nonce != first.request.nonce
    # Its stop is taken, so an answer that comes late is withdrawn and never recorded.
    assert store.stopped(first.request.nonce)
    assert [(f.nonce, f.reason) for f in store.failures()] == [
        (first.request.nonce, FAILURE_LAPSED_REQUEST)
    ]


def test_a_lapsed_decider_counts_as_an_attempt(
    repo: Path, store: RejectStore, config: BranchRejectConfig
) -> None:
    _keep(repo, store)
    route = _route(repo, store, config)
    for attempt in range(branch_reject.MAX_UNRESOLVED_REVIEWS):
        _dispatched(store, _request(repo, route), f"lost{attempt}")
        route = replace(route, now=route.now + DAY)

    with pytest.raises(RejectRefusedError, match="with no verdict 2 times"):
        issue_requests(repo, "feat", route, reasons=REASONS)


def test_a_replaced_request_is_no_rival_of_the_decision(
    repo: Path, store: RejectStore, config: BranchRejectConfig
) -> None:
    keep = _keep(repo, store)
    route = _route(repo, store, config)
    # Both were asked for before the decision below was given.
    earlier = replace(route, now=route.now - 2000)
    _request(repo, earlier)
    second = _request(repo, earlier)
    assert store.mark_stop(second.request.nonce)

    decision = _decide(repo, store, keep)

    assert _approve(repo, route).verdicts == (decision,)


def test_a_request_replaced_while_it_is_dispatched_is_not_admitted(
    repo: Path, store: RejectStore, config: BranchRejectConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    _keep(repo, store)
    first = _request(repo, _route(repo, store, config))
    create = store.create_dispatch

    def replaced_meanwhile(record: DispatchRecord) -> None:
        create(record)
        store.mark_stop(record.nonce)

    monkeypatch.setattr(store, "create_dispatch", replaced_meanwhile)
    with pytest.raises(RejectRefusedError, match="newer request"):
        admit_dispatch(_call(first.prompt), store)
    assert store.read_dispatch(first.request.nonce) is None


def test_a_refused_request_leaves_the_earlier_one_open(
    repo: Path, store: RejectStore, config: BranchRejectConfig
) -> None:
    _keep(repo, store)
    route = _route(repo, store, config)
    first = _request(repo, route)
    with pytest.raises(RejectRefusedError):
        issue_requests(repo, "feat", route, reasons="")
    assert dispatch_problems(_call(first.prompt), store) == []


def test_a_request_past_its_limit_is_not_dispatched(
    repo: Path, store: RejectStore, config: BranchRejectConfig
) -> None:
    """Its decider would be closed by the next request and count as a failed attempt."""
    _keep(repo, store)
    route = _route(repo, store, config)
    first = _request(repo, route)
    made = first.request.created_at

    assert dispatch_problems(_call(first.prompt, made - 1), store) == []
    (problem,) = dispatch_problems(_call(first.prompt, made), store)
    assert "has lapsed" in problem
    assert "branch-reject request" in problem
    with pytest.raises(RejectRefusedError, match="has lapsed"):
        admit_dispatch(_call(first.prompt, made), store)
    assert store.read_dispatch(first.request.nonce) is None
