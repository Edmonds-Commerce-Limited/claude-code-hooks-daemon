"""Tests for vote 3, the decider (Plan 00637 Phase 4, Task 4.3: D4, D5, D6).

After a defender (vote 2) argues keep, or while review threads are unresolved, a
separate Opus-or-above decider is given the inventory, vote 1's reasons and vote 2's
answer and replies `remove` or `complete`. Its verdict is single-use, bound to the
tip and final. The "two keeps close the route" rule is gone, and the rate window only
defers a deletion the votes agreed on.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig, BranchRejectConfig
from claude_code_hooks_daemon.core import branch_keep, branch_reject
from claude_code_hooks_daemon.core.branch_block import BranchBlockError, Lookups, default_lookups
from claude_code_hooks_daemon.core.branch_keep import CompletionKeep
from claude_code_hooks_daemon.core.branch_reject import (
    DECISION_COMPLETE,
    DECISION_CONCEDE,
    DECISION_KEEP,
    DECISION_REMOVE,
    FAILURE_WITHDRAWN_VERDICT,
    STOP_RECORDED,
    STOP_WITHDRAWN,
    VOTE_DECIDE,
    VOTE_DEFEND,
    DispatchCall,
    DispatchRecord,
    KeepRecord,
    RejectDeferredError,
    RejectRefusedError,
    RejectRequest,
    RejectRoute,
    RejectStore,
    ReviewStop,
    TranscriptFacts,
    Verdict,
    approve_removal,
    compose_decider_prompt,
    compute_inventory,
    dispatch_problems,
    issue_requests,
    new_id,
    parse_decision_reply,
    prompt_digest,
    record_review_stop,
)
from claude_code_hooks_daemon.core.branch_reject_markers import (
    DECIDER_AGENT_TYPE,
    REVIEWER_AGENT_TYPE,
)
from claude_code_hooks_daemon.daemon.branch_safety import delete_branches
from claude_code_hooks_daemon.install.agent_assets import BRANCH_REJECT_DECIDER_AGENT_NAME
from claude_code_hooks_daemon.utils.github_issue_validity import GhError
from tests.unit.core.test_branch_reject import (
    DAY,
    HOUR,
    NOW,
    OPUS,
    REASONS,
    _commit,
    _git,
    _issue,
    _main_sha,
    _reviewer,
    _tip,
    config,
    repo,
    store,
    window_of,
)
from tests.unit.core.test_branch_reject_recorder import _reply as _verdict_reply

__all__ = ["config", "repo", "store"]

DECIDER_REASON = "the defence names no consumer of the feature; nothing depends on it"


def _route(
    repo: Path, store: RejectStore, config: BranchRejectConfig, *, now: float = NOW
) -> RejectRoute:
    return RejectRoute(
        store=store,
        ledger_path=repo / config.ledger_path,
        config=config,
        now=now,
        default_ref="main",
    )


def _keep(repo: Path, store: RejectStore, agent: str = "defender") -> Verdict:
    """Vote 2 argued keep on the current tip."""
    return _issue(repo, store, decision=DECISION_KEEP, reviewer=_reviewer(agent))


def _decide(
    repo: Path,
    store: RejectStore,
    answers: Verdict,
    *,
    decision: str = DECISION_REMOVE,
    agent: str = "decider",
) -> Verdict:
    """A vote-3 request answering ``answers``, its dispatch and the decider's verdict."""
    nonce = new_id()
    request = RejectRequest(
        nonce=nonce,
        branch=answers.branch,
        tip=answers.tip,
        default_sha=answers.default_sha,
        inventory=answers.inventory,
        reviewers_required=1,
        prompt_sha256="c" * 64,
        created_at=NOW - 1800,
        reasons=REASONS,
        vote=VOTE_DECIDE,
        answers=answers.verdict_id,
    )
    store.write_request(request)
    reviewer = _reviewer(agent)
    store.write_dispatch(DispatchRecord(nonce, reviewer.session_id, "toolu_d", reviewer.agent_id))
    verdict = Verdict(
        verdict_id=nonce,
        nonce=nonce,
        branch=answers.branch,
        tip=answers.tip,
        default_sha=answers.default_sha,
        inventory=answers.inventory,
        items=(),
        overall=decision,
        issued_at=NOW - 1200,
        reviewer=reviewer,
        vote=VOTE_DECIDE,
        reason=DECIDER_REASON,
    )
    store.write_verdict(verdict)
    return verdict


def _lookups(
    *,
    issues: frozenset[int] = frozenset({12, 13}),
    plans: dict[int, str] | None = None,
    gh_error: str = "",
    plan_error: str = "",
) -> Lookups:
    """Citation lookups: the issues that exist, each plan's status, or an unreadable source."""
    known = {637: "In Progress", 500: "Complete"} if plans is None else plans

    def gh(args: Sequence[str]) -> str:
        if gh_error:
            raise GhError(gh_error)
        number = int(args[1].rsplit("/", 1)[1])
        if number not in issues:
            raise GhError("gh exited 1: gh: Not Found (HTTP 404)")
        return f"{number}\n"

    def plan_status(number: int) -> str | None:
        if plan_error:
            raise BranchBlockError(plan_error)
        return known.get(number)

    return Lookups(gh=gh, plan_status=plan_status, default_ref="main")


def _approve(repo: Path, route: RejectRoute) -> branch_reject.RemovalApproval:
    return approve_removal(repo, "feat", _tip(repo), route, default_ref="main")


class TestThePrompt:
    def test_it_carries_the_inventory_and_both_votes(self, repo: Path, store: RejectStore) -> None:
        keep = _keep(repo, store)
        inventory = compute_inventory(repo, "feat", "main")
        prompt = compose_decider_prompt(
            nonce="d" * 32,
            branch="feat",
            tip=_tip(repo),
            default_sha=_main_sha(repo),
            commits=[(sha, "add feature") for sha in inventory.commits],
            paths=inventory.paths,
            reasons=REASONS,
            defence=keep,
            evidence="",
        )
        assert prompt.startswith(f"[branch-reject review] nonce {'d' * 32}\n")
        assert _tip(repo) in prompt
        assert "src/feature.py" in prompt
        assert REASONS in prompt
        assert "vote 2" in prompt.lower()
        assert f"commit {inventory.commits[0]} keep: scratch" in prompt
        assert f"BRANCH-REJECT-DECISION nonce={'d' * 32} tip={_tip(repo)}" in prompt
        assert "decision remove|complete" in prompt
        assert "work <" in prompt

    def test_vote_two_with_no_answer_is_stated_as_keep(self, repo: Path) -> None:
        prompt = compose_decider_prompt(
            nonce="d" * 32,
            branch="feat",
            tip=_tip(repo),
            default_sha=_main_sha(repo),
            commits=[],
            paths=(),
            reasons=REASONS,
            defence=None,
            evidence="vote 2 ended with no verdict 2 times",
        )
        assert "vote 2 ended with no verdict 2 times" in prompt
        assert "counts as keep" in prompt


class TestParsing:
    @pytest.mark.parametrize("decision", [DECISION_REMOVE, DECISION_COMPLETE])
    def test_both_decisions_parse(self, repo: Path, store: RejectStore, decision: str) -> None:
        keep = _keep(repo, store)
        request = _decide(repo, store, keep)
        work = "Plan 00637 Task 4.9" if decision == DECISION_COMPLETE else ""
        reply = (
            "I read the work.\n"
            f"BRANCH-REJECT-DECISION nonce={request.nonce} tip={request.tip}\n"
            f"reason {DECIDER_REASON}\n"
            f"decision {decision}\n"
            + (f"work {work}\n" if work else "")
            + "END-BRANCH-REJECT-DECISION"
        )
        stored = store.read_request(request.nonce)
        assert stored is not None
        assert parse_decision_reply(reply, stored) == (decision, DECIDER_REASON, work)

    @pytest.mark.parametrize(
        "body",
        [
            "reason x\ndecision keep",
            "decision remove",
            "reason \ndecision remove",
            "reason x\ndecision remove\ntrailing",
            "reason x\ndecision complete",
            "reason x\ndecision complete\nwork ",
            "reason x\ndecision remove\nwork #12",
            "reason x\nwork #12\ndecision complete",
        ],
    )
    def test_a_malformed_block_is_refused(self, repo: Path, store: RejectStore, body: str) -> None:
        request = _decide(repo, store, _keep(repo, store))
        stored = store.read_request(request.nonce)
        assert stored is not None
        reply = (
            f"BRANCH-REJECT-DECISION nonce={request.nonce} tip={request.tip}\n{body}\n"
            "END-BRANCH-REJECT-DECISION"
        )
        with pytest.raises(RejectRefusedError):
            parse_decision_reply(reply, stored)


class TestIssuing:
    def test_a_vote_two_keep_issues_the_decider(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        keep = _keep(repo, store)
        (issued,) = issue_requests(repo, "feat", _route(repo, store, config), reasons=REASONS)
        assert issued.request.vote == VOTE_DECIDE
        assert issued.request.answers == keep.verdict_id
        assert "scratch" in issued.prompt
        assert "BRANCH-REJECT-DECISION" in issued.prompt

    def test_no_keep_issues_the_defender(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        (issued,) = issue_requests(repo, "feat", _route(repo, store, config), reasons=REASONS)
        assert issued.request.vote == VOTE_DEFEND

    def test_unresolved_threads_send_a_concession_to_the_decider(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        concede = _issue(repo, store, reviewer=_reviewer("defender"))
        (issued,) = issue_requests(
            repo,
            "feat",
            _route(repo, store, config),
            reasons=REASONS,
            decider_required="pull request #7 has 2 unresolved review thread(s)",
        )
        assert issued.request.vote == VOTE_DECIDE
        assert issued.request.answers == concede.verdict_id
        assert "pull request #7 has 2 unresolved review thread(s)" in issued.prompt

    def test_two_prior_keeps_no_longer_refuse(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        for index in range(2):
            store.write_keep(
                KeepRecord(
                    verdict_id=new_id(),
                    branch="feat",
                    tip=f"{index}" * 40,
                    commits=(),
                    reasons=(f"earlier keep {index}",),
                    recorded_at=NOW - 3600,
                )
            )
        (issued,) = issue_requests(repo, "feat", _route(repo, store, config), reasons=REASONS)
        assert issued.request.vote == VOTE_DEFEND
        assert "earlier keep 1" in issued.prompt

    def test_a_recorded_keep_without_its_verdict_is_named_with_its_reasons(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        """The first request on a name was vote 3 and said vote 2 gave no answer (GitHub #823)."""
        keep = KeepRecord(
            verdict_id=new_id(),
            branch="older-name",
            tip=_tip(repo),
            commits=(),
            reasons=("the parser has a consumer",),
            recorded_at=NOW - 3600,
        )
        store.write_keep(keep)

        (issued,) = issue_requests(repo, "feat", _route(repo, store, config), reasons=REASONS)

        assert issued.request.vote == VOTE_DECIDE
        assert keep.verdict_id in issued.prompt
        assert "older-name" in issued.prompt
        assert "the parser has a consumer" in issued.prompt
        assert "gave no answer" not in issued.prompt

    def test_a_final_complete_refuses_a_new_request_for_that_tip(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        _decide(repo, store, _keep(repo, store), decision=DECISION_COMPLETE)
        with pytest.raises(RejectRefusedError, match="final"):
            issue_requests(repo, "feat", _route(repo, store, config), reasons=REASONS)

    def test_a_decider_ending_with_no_verdict_is_redispatched_then_left_open(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        _keep(repo, store)
        route = _route(repo, store, config)
        for attempt in range(branch_reject.MAX_UNRESOLVED_REVIEWS):
            (issued,) = issue_requests(repo, "feat", route, reasons=REASONS)
            assert issued.request.vote == VOTE_DECIDE
            store.write_dispatch(
                DispatchRecord(issued.request.nonce, "s1", f"toolu_{attempt}", f"lost{attempt}")
            )
            # The decider stopped with no verdict: the attempt is over, not pending.
            assert store.mark_stop(issued.request.nonce)
        with pytest.raises(RejectRefusedError) as refused:
            issue_requests(repo, "feat", route, reasons=REASONS)
        assert "open" in str(refused.value)
        assert "human" not in str(refused.value)


class TestOneDeciderPerTip:
    """A remove cannot be re-rolled: one vote-3 request may be live on a tip at a time."""

    def test_a_second_decider_request_replaces_one_that_is_undispatched(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        _keep(repo, store)
        route = _route(repo, store, config)
        (first,) = issue_requests(repo, "feat", route, reasons=REASONS)
        assert first.request.vote == VOTE_DECIDE
        (second,) = issue_requests(repo, "feat", route, reasons=REASONS)
        live = branch_reject.live_decider_requests(store, _tip(repo))
        assert [r.nonce for r in live] == [second.request.nonce]

    def test_a_second_decider_request_is_refused_while_the_first_decider_runs(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        _keep(repo, store)
        route = _route(repo, store, config)
        (first,) = issue_requests(repo, "feat", route, reasons=REASONS)
        store.write_dispatch(DispatchRecord(first.request.nonce, "s1", "toolu_d", "decider"))
        with pytest.raises(RejectRefusedError, match="has not stopped") as refused:
            issue_requests(repo, "feat", route, reasons=REASONS)
        assert first.request.nonce[:12] in str(refused.value)

    def test_a_decider_that_stopped_with_no_verdict_no_longer_blocks(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        _keep(repo, store)
        route = _route(repo, store, config)
        (first,) = issue_requests(repo, "feat", route, reasons=REASONS)
        store.write_dispatch(DispatchRecord(first.request.nonce, "s1", "toolu_d", "decider"))
        assert store.mark_stop(first.request.nonce)
        (second,) = issue_requests(repo, "feat", route, reasons=REASONS)
        assert second.request.vote == VOTE_DECIDE

    def test_a_remove_is_refused_unless_it_is_the_only_decider_request(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        keep = _keep(repo, store)
        decider = _decide(repo, store, keep)
        rival = replace(store_request(store, decider.nonce), nonce=new_id())
        store.write_request(rival)
        route = _route(repo, store, config)
        with pytest.raises(RejectRefusedError, match="one vote-3 request") as refused:
            _approve(repo, route)
        assert rival.nonce[:12] in str(refused.value)
        report = delete_branches(repo, ["feat"], protected_ref="main", reject_route=route)
        assert report.deleted == ()

    def test_a_rival_decider_that_stopped_with_no_verdict_does_not_block_the_remove(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        keep = _keep(repo, store)
        decider = _decide(repo, store, keep)
        rival = replace(store_request(store, decider.nonce), nonce=new_id())
        store.write_request(rival)
        assert store.mark_stop(rival.nonce)
        assert _approve(repo, _route(repo, store, config)).verdicts == (decider,)

    def test_two_remove_verdicts_on_one_tip_refuse(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        keep = _keep(repo, store)
        _decide(repo, store, keep)
        _decide(repo, store, keep, agent="decider2")
        with pytest.raises(RejectRefusedError, match="one vote-3 request"):
            _approve(repo, _route(repo, store, config))

    def test_a_redispatch_of_a_decider_nonce_does_not_invite_a_new_request(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        _keep(repo, store)
        (issued,) = issue_requests(repo, "feat", _route(repo, store, config), reasons=REASONS)
        store.write_dispatch(DispatchRecord(issued.request.nonce, "s1", "toolu_d", "decider"))
        call = DispatchCall(
            session_id="s1",
            tool_use_id="toolu_e",
            subagent_type=DECIDER_AGENT_TYPE,
            prompt=issued.prompt,
            predicted_family="opus",
            resume=False,
            definition_current=True,
        )
        problems = "; ".join(dispatch_problems(call, store))
        assert "already dispatched" in problems
        assert "request` again" not in problems
        assert "one decider per tip" in problems

    @pytest.mark.parametrize("decision", [DECISION_COMPLETE, DECISION_REMOVE])
    def test_a_withdrawn_decision_closes_vote_three_on_the_tip(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig, decision: str
    ) -> None:
        keep = _keep(repo, store)
        route = _route(repo, store, config)
        (first,) = issue_requests(repo, "feat", route, reasons=REASONS)
        assert first.request.vote == VOTE_DECIDE
        assert _stop_reviewer(store, first.request, first.prompt, decision) == STOP_RECORDED
        # Resumed and stopped again: the verdict is withdrawn, the decision stays final.
        assert _stop_reviewer(store, first.request, first.prompt, decision) == STOP_WITHDRAWN
        assert store.read_verdict(first.request.nonce) is None
        assert [(f.nonce, f.reason) for f in store.failures()] == [
            (first.request.nonce, FAILURE_WITHDRAWN_VERDICT)
        ]
        with pytest.raises(RejectRefusedError, match="withdrawn") as refused:
            issue_requests(repo, "feat", route, reasons=REASONS)
        assert "open work" in str(refused.value)
        deciders = [r for r in store.requests() if r.vote == VOTE_DECIDE]
        assert [r.nonce for r in deciders] == [first.request.nonce]
        # Even a remove from a rival decider on file cannot reach a delete.
        _decide(repo, store, keep, agent="decider2")
        with pytest.raises(RejectRefusedError, match="withdrawn"):
            _approve(repo, route)
        report = delete_branches(repo, ["feat"], protected_ref="main", reject_route=route)
        assert report.deleted == ()

    def test_a_withdrawal_is_recorded_before_the_verdict_is_removed(
        self,
        repo: Path,
        store: RejectStore,
        config: BranchRejectConfig,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _keep(repo, store)
        route = _route(repo, store, config)
        (first,) = issue_requests(repo, "feat", route, reasons=REASONS)
        assert (
            _stop_reviewer(store, first.request, first.prompt, DECISION_COMPLETE) == STOP_RECORDED
        )

        def crash(_verdict_id: str) -> bool:
            raise branch_reject.RejectError("simulated crash while removing the verdict")

        monkeypatch.setattr(store, "withdraw_verdict", crash)
        with pytest.raises(branch_reject.RejectError, match="simulated crash"):
            _stop_reviewer(store, first.request, first.prompt, DECISION_COMPLETE)
        # The crash left the verdict on file, but the withdrawal is already recorded,
        # so vote 3 is closed and no new decider can re-roll it.
        assert [(f.nonce, f.reason) for f in store.failures()] == [
            (first.request.nonce, FAILURE_WITHDRAWN_VERDICT)
        ]
        with pytest.raises(RejectRefusedError, match="final|withdrawn"):
            issue_requests(repo, "feat", route, reasons=REASONS)


def _stop_reviewer(
    store: RejectStore,
    request: RejectRequest,
    prompt: str,
    decision: str,
    *,
    now: float = NOW,
    work: str = "#12",
    lookups: Lookups | None = None,
) -> str:
    """Dispatch (once) and stop the request's agent with the decision; the stop outcome."""
    decider = request.vote == VOTE_DECIDE
    agent_type = DECIDER_AGENT_TYPE if decider else REVIEWER_AGENT_TYPE
    if store.read_dispatch(request.nonce) is None:
        store.write_dispatch(DispatchRecord(request.nonce, "s2", "toolu_d", "agent"))
    if decider:
        reply = (
            f"BRANCH-REJECT-DECISION nonce={request.nonce} tip={request.tip}\n"
            f"reason {DECIDER_REASON}\ndecision {decision}\n"
            + (f"work {work}\n" if decision == DECISION_COMPLETE and work else "")
            + "END-BRANCH-REJECT-DECISION"
        )
    else:
        reply = _verdict_reply(request, decision=decision)
    stop = ReviewStop("s2", "agent", agent_type, agent_type, "toolu_d", False, reply)
    facts = TranscriptFacts(prompt, 1, (OPUS,), False, reply, False)
    return record_review_stop(
        store, stop, facts, now=now, lookups=_lookups() if lookups is None else lookups
    )


class TestAWithdrawnDefence:
    """A vote-2 verdict withdrawn by a resumed defender counts as keep, never a re-roll."""

    def test_a_withdrawn_concession_sends_the_tip_to_vote_three(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        route = _route(repo, store, config)
        (defence,) = issue_requests(repo, "feat", route, reasons=REASONS)
        assert defence.request.vote == VOTE_DEFEND
        request, prompt = defence.request, defence.prompt
        assert _stop_reviewer(store, request, prompt, DECISION_CONCEDE) == STOP_RECORDED
        assert _stop_reviewer(store, request, prompt, DECISION_CONCEDE) == STOP_WITHDRAWN
        (issued,) = issue_requests(repo, "feat", route, reasons=REASONS)
        assert issued.request.vote == VOTE_DECIDE
        assert "withdrawn" in issued.prompt

    def test_a_concession_beside_a_withdrawn_defence_does_not_delete(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        route = _route(repo, store, config)
        (defence,) = issue_requests(repo, "feat", route, reasons=REASONS)
        request, prompt = defence.request, defence.prompt
        assert _stop_reviewer(store, request, prompt, DECISION_CONCEDE) == STOP_RECORDED
        assert _stop_reviewer(store, request, prompt, DECISION_CONCEDE) == STOP_WITHDRAWN
        _issue(repo, store, reviewer=_reviewer("defender2"))
        with pytest.raises(RejectRefusedError, match="vote 3"):
            _approve(repo, route)
        report = delete_branches(repo, ["feat"], protected_ref="main", reject_route=route)
        assert report.deleted == ()


def store_request(store: RejectStore, nonce: str) -> RejectRequest:
    request = store.read_request(nonce)
    assert request is not None
    return request


class TestTheDeciderRecords:
    def test_a_decider_stop_records_a_vote_three_verdict(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        _keep(repo, store)
        (issued,) = issue_requests(repo, "feat", _route(repo, store, config), reasons=REASONS)
        nonce = issued.request.nonce
        store.write_dispatch(DispatchRecord(nonce, "s2", "toolu_d", "decider"))
        reply = (
            f"BRANCH-REJECT-DECISION nonce={nonce} tip={issued.request.tip}\n"
            f"reason {DECIDER_REASON}\ndecision remove\nEND-BRANCH-REJECT-DECISION"
        )
        stop = ReviewStop(
            "s2", "decider", DECIDER_AGENT_TYPE, DECIDER_AGENT_TYPE, "toolu_d", False, reply
        )
        facts = TranscriptFacts(issued.prompt, 1, (OPUS,), False, reply, False)
        outcome = record_review_stop(store, stop, facts, now=NOW, lookups=_lookups())
        assert outcome == branch_reject.STOP_RECORDED
        verdict = store.read_verdict(nonce)
        assert verdict is not None
        assert (verdict.vote, verdict.overall, verdict.reason) == (
            VOTE_DECIDE,
            DECISION_REMOVE,
            DECIDER_REASON,
        )

    def test_a_reviewer_type_stop_on_a_decider_prompt_is_ignored(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        _keep(repo, store)
        (issued,) = issue_requests(repo, "feat", _route(repo, store, config), reasons=REASONS)
        nonce = issued.request.nonce
        store.write_dispatch(DispatchRecord(nonce, "s2", "toolu_d", "decider"))
        stop = ReviewStop(
            "s2", "decider", REVIEWER_AGENT_TYPE, REVIEWER_AGENT_TYPE, "toolu_d", False, "x"
        )
        facts = TranscriptFacts(issued.prompt, 1, (OPUS,), False, "x", False)
        outcome = record_review_stop(store, stop, facts, now=NOW, lookups=_lookups())
        assert outcome == branch_reject.STOP_IGNORED


class TestApproval:
    def test_keep_then_remove_deletes(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        decider = _decide(repo, store, _keep(repo, store))
        route = _route(repo, store, config)
        assert _approve(repo, route).verdicts == (decider,)
        report = delete_branches(repo, ["feat"], protected_ref="main", reject_route=route)
        assert report.deleted == ("feat",)

    def test_keep_then_complete_refuses_as_final(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        _decide(repo, store, _keep(repo, store), decision=DECISION_COMPLETE)
        with pytest.raises(RejectRefusedError, match="final"):
            _approve(repo, _route(repo, store, config))

    def test_a_keep_with_no_decider_refuses_naming_vote_three(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        _keep(repo, store)
        with pytest.raises(RejectRefusedError, match="vote 3"):
            _approve(repo, _route(repo, store, config))

    def test_a_used_decider_verdict_is_refused(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        decider = _decide(repo, store, _keep(repo, store))
        route = _route(repo, store, config)
        branch_reject.record_removal(_approve(repo, route), route)
        with pytest.raises(RejectRefusedError, match="already used"):
            _approve(repo, route)
        assert decider.verdict_id in branch_reject.consumed_verdict_ids(
            branch_reject.read_ledger_entries(route.ledger_path)
        )

    def test_a_moved_tip_refuses_the_decider(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        _decide(repo, store, _keep(repo, store))
        _git(repo, "switch", "-q", "feat")
        _commit(repo, "src/more.py", "y = 2\n", "more")
        _git(repo, "switch", "-q", "main")
        with pytest.raises(RejectRefusedError, match="no reviewer verdict"):
            _approve(repo, _route(repo, store, config))

    def test_the_defender_cannot_be_its_own_decider(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        _decide(repo, store, _keep(repo, store, "same"), agent="same")
        with pytest.raises(RejectRefusedError, match="vote 2's agent"):
            _approve(repo, _route(repo, store, config))

    def test_threads_require_the_decider_even_on_a_concession(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        _issue(repo, store, reviewer=_reviewer("defender"))
        with pytest.raises(RejectRefusedError, match="vote 3"):
            approve_removal(
                repo,
                "feat",
                _tip(repo),
                _route(repo, store, config),
                default_ref="main",
                decider_required="pull request #7 has 1 unresolved review thread(s)",
            )

    def test_past_refuse_after_an_agreed_deletion_defers(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        _issue(repo, store, reviewer=_reviewer("defender"))
        route = _route(repo, store, config)
        with pytest.raises(RejectDeferredError) as deferred:
            approve_removal(
                repo, "feat", _tip(repo), route, default_ref="main", pending=window_of(config)
            )
        message = str(deferred.value)
        assert "deferred" in message
        assert "reopens" in message
        assert "human" not in message


class TestADeferredRemoveStaysActionable:
    """A vote-3 ``remove`` the rate window defers stays actionable until the window
    reopens, and only on the tip it was voted on (Plan 00637 Task 4.9 follow-up)."""

    def _defer(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> tuple[Verdict, float]:
        decider = _decide(repo, store, _keep(repo, store))
        route = _route(repo, store, config)
        with pytest.raises(RejectDeferredError):
            approve_removal(
                repo, "feat", _tip(repo), route, default_ref="main", pending=window_of(config)
            )
        return decider, NOW + config.window_days * DAY

    def test_the_deferral_is_recorded_against_the_verdict(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        decider, reopens = self._defer(repo, store, config)
        held = store.deferral(decider.verdict_id)
        assert held is not None
        assert (held.tip, held.reopens_at) == (decider.tip, reopens)

    def test_it_is_still_actionable_once_the_window_reopens(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        decider, reopens = self._defer(repo, store, config)
        later = reopens + HOUR
        # Past the verdict's own lifetime: without the deferral it would have expired.
        assert later > decider.issued_at + config.verdict_lifetime_hours * HOUR
        approval = _approve(repo, _route(repo, store, config, now=later))
        assert [v.verdict_id for v in approval.verdicts] == [decider.verdict_id]

    def test_without_a_deferral_the_same_delay_expires(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        _decide(repo, store, _keep(repo, store))
        later = NOW + config.window_days * DAY + HOUR
        with pytest.raises(RejectRefusedError, match="expired"):
            _approve(repo, _route(repo, store, config, now=later))

    def test_it_expires_a_lifetime_after_the_window_reopens(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        _decider, reopens = self._defer(repo, store, config)
        late = reopens + config.verdict_lifetime_hours * HOUR
        with pytest.raises(RejectRefusedError, match="expired"):
            _approve(repo, _route(repo, store, config, now=late))

    def test_a_tip_moved_since_the_vote_is_never_deleted(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        _decider, reopens = self._defer(repo, store, config)
        _git(repo, "switch", "-q", "feat")
        _commit(repo, "src/more.py", "y = 2\n", "more")
        _git(repo, "switch", "-q", "main")
        with pytest.raises(RejectRefusedError, match="no reviewer verdict"):
            _approve(repo, _route(repo, store, config, now=reopens + HOUR))

    def test_a_deferral_naming_another_tip_holds_nothing(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        decider = _decide(repo, store, _keep(repo, store))
        reopens = NOW + config.window_days * DAY
        store.record_deferral(branch_reject.Deferral(decider.verdict_id, "f" * 40, reopens, NOW))
        with pytest.raises(RejectRefusedError, match="expired"):
            _approve(repo, _route(repo, store, config, now=reopens + HOUR))

    def test_a_deferral_past_one_window_is_ignored(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        decider = _decide(repo, store, _keep(repo, store))
        reopens = NOW + 3 * config.window_days * DAY
        store.record_deferral(branch_reject.Deferral(decider.verdict_id, decider.tip, reopens, NOW))
        with pytest.raises(RejectRefusedError, match="expired"):
            _approve(repo, _route(repo, store, config, now=NOW + 2 * DAY))

    @pytest.mark.parametrize("shift", [-DAY, DAY, 3 * DAY])
    def test_a_repeat_deferral_never_moves_the_first(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig, shift: float
    ) -> None:
        decider, reopens = self._defer(repo, store, config)
        store.record_deferral(
            branch_reject.Deferral(decider.verdict_id, decider.tip, reopens + shift, NOW + DAY)
        )
        held = store.deferral(decider.verdict_id)
        assert held is not None
        assert (held.reopens_at, held.deferred_at) == (reopens, NOW)

    def test_a_retry_while_the_window_stays_full_keeps_the_first_deferral(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        decider, reopens = self._defer(repo, store, config)
        retry = reopens + HOUR
        with pytest.raises(RejectDeferredError):
            approve_removal(
                repo,
                "feat",
                _tip(repo),
                _route(repo, store, config, now=retry),
                default_ref="main",
                pending=window_of(config),
            )
        held = store.deferral(decider.verdict_id)
        assert held is not None
        assert (held.reopens_at, held.deferred_at) == (reopens, NOW)
        # Its validity still runs from the FIRST reopening, however often it is retried.
        with pytest.raises(RejectRefusedError, match="expired"):
            _approve(
                repo,
                _route(repo, store, config, now=reopens + config.verdict_lifetime_hours * HOUR),
            )

    def test_executing_the_vote_removes_its_deferral(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        decider, reopens = self._defer(repo, store, config)
        route = _route(repo, store, config, now=reopens + HOUR)
        branch_reject.record_removal(_approve(repo, route), route)
        assert store.deferral(decider.verdict_id) is None

    def test_an_expired_deferral_is_pruned(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        decider, reopens = self._defer(repo, store, config)
        late = reopens + config.verdict_lifetime_hours * HOUR
        with pytest.raises(RejectRefusedError, match="expired"):
            _approve(repo, _route(repo, store, config, now=late))
        assert store.deferral(decider.verdict_id) is None

    def test_a_live_deferral_is_not_pruned(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        decider, reopens = self._defer(repo, store, config)
        _approve(repo, _route(repo, store, config, now=reopens - HOUR))
        assert store.deferral(decider.verdict_id) is not None

    def test_a_void_deferral_is_pruned(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        decider = _decide(repo, store, _keep(repo, store))
        reopens = NOW + 3 * config.window_days * DAY
        store.record_deferral(branch_reject.Deferral(decider.verdict_id, decider.tip, reopens, NOW))
        with pytest.raises(RejectRefusedError, match="expired"):
            _approve(repo, _route(repo, store, config, now=NOW + 2 * DAY))
        assert store.deferral(decider.verdict_id) is None

    def test_a_damaged_deferral_fails_closed(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        decider, reopens = self._defer(repo, store, config)
        (store.root / "deferrals" / f"{decider.verdict_id}.json").write_text("{", encoding="utf-8")
        with pytest.raises(branch_reject.RejectError):
            _approve(repo, _route(repo, store, config, now=reopens + HOUR))


class TestTheDispatchGate:
    def test_the_shipped_decider_is_the_type_the_gate_expects(self) -> None:
        assert BRANCH_REJECT_DECIDER_AGENT_NAME == DECIDER_AGENT_TYPE

    def _call(self, prompt: str, subagent_type: str, family: str | None = "opus") -> DispatchCall:
        return DispatchCall(
            session_id="s1",
            tool_use_id="toolu_g",
            subagent_type=subagent_type,
            prompt=prompt,
            predicted_family=family,
            resume=False,
            definition_current=True,
        )

    def test_a_decider_prompt_runs_only_on_the_decider_type(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        _keep(repo, store)
        (issued,) = issue_requests(repo, "feat", _route(repo, store, config), reasons=REASONS)
        assert prompt_digest(issued.prompt) == issued.request.prompt_sha256
        assert dispatch_problems(self._call(issued.prompt, DECIDER_AGENT_TYPE), store) == []
        wrong = dispatch_problems(self._call(issued.prompt, REVIEWER_AGENT_TYPE), store)
        assert any(DECIDER_AGENT_TYPE in problem for problem in wrong)

    def test_a_decider_below_opus_is_denied(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        _keep(repo, store)
        (issued,) = issue_requests(repo, "feat", _route(repo, store, config), reasons=REASONS)
        problems = dispatch_problems(self._call(issued.prompt, DECIDER_AGENT_TYPE, "sonnet"), store)
        assert any("below Opus" in problem for problem in problems)


class TestCompletionFinality:
    """A vote-3 ``complete`` writes a completion record; while it is live the decision is
    final for the same WORK, and once it is overdue the branch returns to the vote
    (Plan 00637 Task 4.4, D7)."""

    @staticmethod
    def _complete_with_prompt(
        repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> tuple[RejectRequest, str]:
        _keep(repo, store)
        (issued,) = issue_requests(repo, "feat", _route(repo, store, config), reasons=REASONS)
        assert _stop_reviewer(store, issued.request, issued.prompt, DECISION_COMPLETE) == (
            STOP_RECORDED
        )
        return issued.request, issued.prompt

    @classmethod
    def _complete(cls, repo: Path, store: RejectStore, config: BranchRejectConfig) -> RejectRequest:
        return cls._complete_with_prompt(repo, store, config)[0]

    def test_only_a_vote_three_complete_writes_the_record(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        _keep(repo, store)
        assert store.completions() == []
        request = self._complete(repo, store, config)
        (record,) = store.completions()
        assert (record.verdict_id, record.branch, record.tip) == (
            request.nonce,
            "feat",
            _tip(repo),
        )
        assert record.recorded_at == NOW
        assert record.citation == "#12"

    def test_a_remove_writes_no_record(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        _keep(repo, store)
        (issued,) = issue_requests(repo, "feat", _route(repo, store, config), reasons=REASONS)
        _stop_reviewer(store, issued.request, issued.prompt, DECISION_REMOVE)
        assert store.completions() == []

    def test_an_empty_commit_after_complete_is_refused_as_the_same_work(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        self._complete(repo, store, config)
        _git(repo, "switch", "-q", "feat")
        _git(repo, "commit", "-q", "--allow-empty", "-m", "empty: earns no new vote")
        _git(repo, "switch", "-q", "main")
        with pytest.raises(RejectRefusedError, match="same work") as refused:
            issue_requests(
                repo, "feat", _route(repo, store, config, now=NOW + DAY), reasons=REASONS
            )
        assert "human" not in str(refused.value)
        assert store.completions()[0].branch in str(refused.value)

    @pytest.mark.parametrize("moved", [False, True])
    def test_past_the_date_the_work_returns_to_vote_two_with_the_record_as_evidence(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig, moved: bool
    ) -> None:
        self._complete(repo, store, config)
        if moved:
            _git(repo, "switch", "-q", "feat")
            _git(repo, "commit", "-q", "--allow-empty", "-m", "a token commit")
            _git(repo, "switch", "-q", "main")
        days = BranchesConfig().effective_pool_max_age("merged")
        late = NOW + days * DAY
        (issued,) = issue_requests(
            repo, "feat", _route(repo, store, config, now=late), reasons=REASONS
        )
        assert issued.request.vote == VOTE_DEFEND
        assert "not completed" in issued.prompt
        assert "kept on " in issued.prompt

    def test_after_the_lapse_the_old_decider_is_no_rival(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        self._complete(repo, store, config)
        late = NOW + BranchesConfig().effective_pool_max_age("merged") * DAY
        route = _route(repo, store, config, now=late)
        (defence,) = issue_requests(repo, "feat", route, reasons=REASONS)
        _stop_reviewer(store, defence.request, defence.prompt, DECISION_KEEP, now=late)
        (decider,) = issue_requests(repo, "feat", route, reasons=REASONS)
        assert decider.request.vote == VOTE_DECIDE

    def test_the_old_complete_still_refuses_a_delete_before_the_date(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        self._complete(repo, store, config)
        with pytest.raises(RejectRefusedError, match="final"):
            _approve(repo, _route(repo, store, config, now=NOW + DAY))

    @pytest.mark.parametrize("merged", [True, False])
    def test_a_reused_name_is_new_work_and_is_voted_on(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig, merged: bool
    ) -> None:
        self._complete(repo, store, config)
        if merged:
            _git(repo, "merge", "-q", "--no-ff", "--no-edit", "feat")
        _git(repo, "branch", "-q", "-D", "feat")
        _git(repo, "switch", "-q", "-c", "feat")
        _commit(repo, "src/other.py", "z = 3\n", "unrelated work under the old name")
        _git(repo, "switch", "-q", "main")
        # Well inside the old record's date: only a name links the two, so it is no refusal.
        (issued,) = issue_requests(
            repo, "feat", _route(repo, store, config, now=NOW + DAY), reasons=REASONS
        )
        assert issued.request.vote == VOTE_DEFEND
        assert "not completed" not in issued.prompt

    def test_cite_and_extend_refuse_a_record_whose_work_ended(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        self._complete(repo, store, config)
        refs = ("refs/heads/main",)
        cited = branch_reject.cite_kept_branch(
            store, repo, "feat", "#12", default_refs=refs, lookups=_lookups()
        )
        assert cited.citation == "#12"
        _git(repo, "merge", "-q", "--no-ff", "--no-edit", "feat")
        with pytest.raises(RejectRefusedError, match="no standing completion record"):
            branch_reject.cite_kept_branch(
                store, repo, "feat", "#13", default_refs=refs, lookups=_lookups()
            )
        with pytest.raises(RejectRefusedError, match="no standing completion record"):
            branch_reject.extend_kept_branch(
                store, repo, "feat", "more", default_refs=refs, now=NOW + DAY, days=7
            )

    def test_a_withdrawn_complete_leaves_no_completion_record(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        request, prompt = self._complete_with_prompt(repo, store, config)
        # Resumed and stopped again: the complete is withdrawn.
        assert _stop_reviewer(store, request, prompt, DECISION_COMPLETE) == STOP_WITHDRAWN
        assert store.completions() == []
        # Vote 3 stays closed on the tip: the withdrawal, not the record, closes it.
        with pytest.raises(RejectRefusedError, match="withdrawn"):
            issue_requests(
                repo, "feat", _route(repo, store, config, now=NOW + DAY), reasons=REASONS
            )

    def test_a_crash_mid_withdrawal_still_voids_the_completion_record(
        self,
        repo: Path,
        store: RejectStore,
        config: BranchRejectConfig,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        request, prompt = self._complete_with_prompt(repo, store, config)

        def crash(_verdict_id: str) -> bool:
            raise branch_reject.RejectError("simulated crash after the withdrawal was recorded")

        monkeypatch.setattr(store, "withdraw_completion", crash)
        with pytest.raises(branch_reject.RejectError, match="simulated crash"):
            _stop_reviewer(store, request, prompt, DECISION_COMPLETE)
        # The record file survived the crash, but its verdict is recorded as withdrawn.
        assert store.completions() == []


class TestEveryKeepIsCited:
    """A vote-3 `complete` (the only KEEP that holds a branch) is recorded only with
    completion work cited in its decision block that resolves to an existing plan or
    issue, through the real recorder path (Plan 00637 Phase 4 success criterion)."""

    def _issued(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> tuple[RejectRequest, str]:
        _keep(repo, store)
        (issued,) = issue_requests(repo, "feat", _route(repo, store, config), reasons=REASONS)
        return issued.request, issued.prompt

    @pytest.mark.parametrize("work", ["Plan 00637 Task 4.9", "Plan 00500", "#12", "issue #13"])
    def test_a_complete_records_its_resolved_citation(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig, work: str
    ) -> None:
        request, prompt = self._issued(repo, store, config)
        assert _stop_reviewer(store, request, prompt, DECISION_COMPLETE, work=work) == (
            STOP_RECORDED
        )
        (record,) = store.completions()
        assert record.citation == work
        branch_reject.resolve_citation(record.citation, _lookups())

    @pytest.mark.parametrize(
        ("work", "lookups", "reason"),
        [
            ("", None, branch_reject.FAILURE_UNPARSEABLE_REPLY),
            ("whatever needs doing", None, branch_reject.FAILURE_UNCITED_COMPLETE),
            ("Plan 09999 Task 1.1", None, branch_reject.FAILURE_UNCITED_COMPLETE),
            ("#99", None, branch_reject.FAILURE_UNCITED_COMPLETE),
            ("#12", "gh", branch_reject.FAILURE_UNCITED_COMPLETE),
            ("Plan 00637", "plans", branch_reject.FAILURE_UNCITED_COMPLETE),
        ],
    )
    def test_a_complete_without_a_resolvable_citation_is_never_recorded(
        self,
        repo: Path,
        store: RejectStore,
        config: BranchRejectConfig,
        work: str,
        lookups: str | None,
        reason: str,
    ) -> None:
        request, prompt = self._issued(repo, store, config)
        unreadable = {
            None: _lookups(),
            "gh": _lookups(gh_error="gh is not installed"),
            "plans": _lookups(plan_error="the plan tree is gone"),
        }[lookups]
        outcome = _stop_reviewer(
            store, request, prompt, DECISION_COMPLETE, work=work, lookups=unreadable
        )
        assert outcome == branch_reject.STOP_IGNORED
        assert store.read_verdict(request.nonce) is None
        assert store.completions() == []
        assert [(f.nonce, f.reason) for f in store.failures()] == [(request.nonce, reason)]

    def test_a_remove_consults_no_lookup(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        request, prompt = self._issued(repo, store, config)
        broken = _lookups(gh_error="gh is not installed", plan_error="the plan tree is gone")
        assert _stop_reviewer(store, request, prompt, DECISION_REMOVE, lookups=broken) == (
            STOP_RECORDED
        )

    def test_the_keep_date_rule_has_one_home(self) -> None:
        assert branch_reject.completion_days is branch_keep.completion_days
        config = BranchesConfig()
        assert branch_keep.completion_days(config) == config.effective_pool_max_age("merged")


class TestACitationResolves:
    """`branch-reject cite` resolves its citation: a plan folder that exists (live or
    Completed/) or an issue that exists; gh unavailable refuses, never crashes."""

    def _cite(
        self,
        repo: Path,
        store: RejectStore,
        config: BranchRejectConfig,
        citation: str,
        lookups: Lookups,
    ) -> CompletionKeep:
        TestCompletionFinality()._complete(repo, store, config)
        return branch_reject.cite_kept_branch(
            store, repo, "feat", citation, default_refs=("refs/heads/main",), lookups=lookups
        )

    @pytest.mark.parametrize(
        "citation", ["Plan 00637 Task 4.9", "plan 00637", "Plan 00500 Task 1.1", "#12", "issue #13"]
    )
    def test_an_existing_plan_or_issue_is_cited(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig, citation: str
    ) -> None:
        assert self._cite(repo, store, config, citation, _lookups()).citation == citation

    @pytest.mark.parametrize(
        ("citation", "named"), [("Plan 09999 Task 1.1", "no plan 09999"), ("#99", "no issue #99")]
    )
    def test_a_missing_plan_or_issue_is_refused(
        self,
        repo: Path,
        store: RejectStore,
        config: BranchRejectConfig,
        citation: str,
        named: str,
    ) -> None:
        with pytest.raises(RejectRefusedError, match=named):
            self._cite(repo, store, config, citation, _lookups())
        assert [keep.citation for keep in store.completions()] == ["#12"]

    def test_gh_unavailable_refuses_with_a_clear_message(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        with pytest.raises(RejectRefusedError) as refused:
            self._cite(repo, store, config, "#12", _lookups(gh_error="gh is not installed"))
        message = str(refused.value)
        assert "#12 could not be checked" in message
        assert "gh is not installed" in message
        assert [keep.citation for keep in store.completions()] == ["#12"]

    def test_an_unreadable_plan_tree_refuses(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        with pytest.raises(RejectRefusedError, match="could not be checked"):
            self._cite(
                repo, store, config, "Plan 00637", _lookups(plan_error="the plan tree is gone")
            )

    def test_an_unexpected_gh_answer_refuses(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        def gh(_args: Sequence[str]) -> str:
            return "not a number"

        lookups = Lookups(gh=gh, plan_status=lambda _n: None, default_ref="main")
        with pytest.raises(RejectRefusedError, match="could not be checked"):
            self._cite(repo, store, config, "#12", lookups)

    def test_the_real_plan_reader_finds_live_and_completed_plans(self, repo: Path) -> None:
        plans = repo / "CLAUDE" / "Plan"
        (plans / "00001-live").mkdir(parents=True)
        (plans / "00001-live" / "PLAN.md").write_text("# Plan 00001\n\n**Status**: In Progress\n")
        (plans / "Completed" / "00002-done").mkdir(parents=True)
        (plans / "Completed" / "00002-done" / "PLAN.md").write_text(
            "# Plan 00002\n\n**Status**: Complete\n"
        )
        lookups = replace(default_lookups(repo, "main"), gh=_lookups().gh)
        branch_reject.resolve_citation("Plan 00001 Task 1.1", lookups)
        branch_reject.resolve_citation("Plan 00002", lookups)
        with pytest.raises(RejectRefusedError, match="no plan 00003"):
            branch_reject.resolve_citation("Plan 00003", lookups)
