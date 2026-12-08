"""Pin: the only delete tier that removes work no proof clears is ``rejected-voted``.

Plan 00637 Task 4.9 (THREE-VOTE-REMOVAL.md D1-D4, D8). Every ``TIER_*`` constant the delete path
can report is enumerated here, so a tier added later fails this file until it is classified.
Behaviour is then pinned through ``delete_branches``: with no vote the unproven branch
survives; vote 1 plus a concession, or vote 3 ``remove``, deletes it as ``rejected-voted``;
a keep with no decider, a keep then ``complete`` and a request with no reasons do not.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import BranchRejectConfig
from claude_code_hooks_daemon.core import branch_reject
from claude_code_hooks_daemon.core.branch_reject import (
    DECISION_COMPLETE,
    TIER_REJECTED_VOTED,
    RejectRoute,
    RejectStore,
)
from claude_code_hooks_daemon.daemon import branch_safety
from claude_code_hooks_daemon.daemon.branch_safety import BranchClassification, delete_branches
from tests.unit.core.test_branch_reject import (
    NOW,
    _git,
    _issue,
    config,
    repo,
    store,
)
from tests.unit.core.test_branch_reject_decider import _decide, _keep

__all__ = ["config", "repo", "store"]

#: Tiers the delete path reports because a MACHINE PROOF cleared the work.
PROOF_TIERS = frozenset(
    {
        branch_safety.TIER_MERGED,
        branch_safety.TIER_MERGED_UNPUSHED,
        branch_safety.TIER_MERGED_NOT_IN_HEAD,
        branch_safety.TIER_PATCH_EQUIVALENT,
        branch_safety.TIER_PARK_CARRIED,
        branch_safety.TIER_EMPTY_COMMITS_ONLY,
        branch_safety.TIER_REMOTE_HELD,
        branch_safety.TIER_CONTENT_PRESERVED,
    }
)
#: Tiers that never delete a local branch on their own.
NON_DELETING_TIERS = frozenset({branch_safety.TIER_UNPROVEN, branch_safety.TIER_SURVIVING_CONTENT})


def _all_tiers() -> frozenset[str]:
    names = [
        value
        for module in (branch_safety, branch_reject)
        for key, value in vars(module).items()
        if key.startswith("TIER_") and isinstance(value, str)
    ]
    return frozenset(names)


def _route(repo: Path, store: RejectStore, config: BranchRejectConfig) -> RejectRoute:
    return RejectRoute(
        store=store,
        ledger_path=repo / config.ledger_path,
        config=config,
        now=NOW,
        default_ref="main",
    )


def _delete(repo: Path, route: RejectRoute) -> branch_safety.DeletionReport:
    return delete_branches(repo, ["feat"], protected_ref="main", reject_route=route)


def _exists(repo: Path) -> bool:
    return bool(_git(repo, "for-each-ref", "refs/heads/feat").strip())


class TestEveryTier:
    def test_every_tier_is_classified_here(self) -> None:
        """A new tier fails until it is placed as proof, non-deleting or voted."""
        assert (
            PROOF_TIERS | NON_DELETING_TIERS | {TIER_REJECTED_VOTED} == _all_tiers()
        ), "a delete tier was added: classify it in this pin"

    @pytest.mark.parametrize("tier", sorted(_all_tiers()))
    def test_a_tier_is_safe_only_when_it_is_a_proof(self, tier: str) -> None:
        assert BranchClassification(name="x", tier=tier).is_safe is (tier in PROOF_TIERS)

    def test_the_voted_tier_is_not_a_proof_tier(self) -> None:
        """It is reached only through the route, never from a classification alone."""
        assert TIER_REJECTED_VOTED not in PROOF_TIERS
        assert BranchClassification(name="x", tier=TIER_REJECTED_VOTED).is_safe is False


def _report_tier(monkeypatch: pytest.MonkeyPatch, tier: str) -> None:
    """Make the classifier report ``tier`` (with no refusal) for the unproven ``feat``."""
    real = branch_safety.classify_branch

    # Any: the keyword arguments are classify_branch's own, forwarded untouched.
    def forced(repo: Path, name: str, **kwargs: Any) -> BranchClassification:
        found = real(repo, name, **kwargs)
        assert found.tier == branch_safety.TIER_UNPROVEN, "the fixture's work must be unproven"
        return replace(found, tier=tier, refusal=None)

    monkeypatch.setattr(branch_safety, "classify_branch", forced)


#: Every tier the classifier could report that is not a machine proof.
UNPROOF_TIERS = sorted(_all_tiers() - PROOF_TIERS)


class TestTheGatingDecidesWhatDeletesUnprovenWork:
    """Derived from what ``delete_branches`` DOES with unproven work, not from the constants.

    The fixture's ``feat`` holds a commit nothing else has. For each tier the
    classifier could report that is not a proof, the delete runs with no vote, and
    again after vote 1 plus a concession; the tiers under which the work went are
    read back from the report. A proof tier is left out: reporting one IS the
    classifier's claim that nothing is lost, which its own tests pin.
    """

    @pytest.mark.parametrize("tier", UNPROOF_TIERS)
    def test_no_vote_never_deletes_it_whatever_tier_is_reported(
        self,
        tier: str,
        repo: Path,
        store: RejectStore,
        config: BranchRejectConfig,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _report_tier(monkeypatch, tier)
        assert _delete(repo, _route(repo, store, config)).deleted == ()
        assert _exists(repo)

    def test_with_the_votes_only_rejected_voted_ever_deletes_it(
        self,
        repo: Path,
        store: RejectStore,
        config: BranchRejectConfig,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        tip = _git(repo, "rev-parse", "refs/heads/feat").strip()
        deleted_as: dict[str, set[str | None]] = {}
        for tier in UNPROOF_TIERS:
            if not _exists(repo):
                _git(repo, "branch", "feat", tip)
            _issue(repo, store)
            with monkeypatch.context() as patched:
                _report_tier(patched, tier)
                report = _delete(repo, _route(repo, store, config))
            gone = {c.tier for c in report.classifications if c.name in report.deleted}
            if gone:
                deleted_as[tier] = gone
        assert deleted_as == {branch_safety.TIER_UNPROVEN: {TIER_REJECTED_VOTED}}


class TestTheVotedTierNeedsTheVotes:
    def test_no_vote_never_deletes_unproven_work(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        assert _delete(repo, _route(repo, store, config)).deleted == ()
        assert delete_branches(repo, ["feat"], protected_ref="main").deleted == ()
        assert _exists(repo)

    def test_vote_one_plus_a_concession_deletes_as_rejected_voted(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        _issue(repo, store)
        report = _delete(repo, _route(repo, store, config))
        assert report.deleted == ("feat",)
        assert report.classifications[0].tier == TIER_REJECTED_VOTED

    def test_a_concession_without_vote_one_deletes_nothing(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        verdict = _issue(repo, store)
        path = store.root / "requests" / f"{verdict.nonce}.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        del payload["reasons"]
        path.write_text(json.dumps(payload), encoding="utf-8")
        assert _delete(repo, _route(repo, store, config)).deleted == ()
        assert _exists(repo)

    def test_a_keep_then_a_vote_three_remove_deletes_as_rejected_voted(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        _decide(repo, store, _keep(repo, store))
        report = _delete(repo, _route(repo, store, config))
        assert report.deleted == ("feat",)
        assert report.classifications[0].tier == TIER_REJECTED_VOTED

    def test_a_keep_alone_deletes_nothing(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        _keep(repo, store)
        assert _delete(repo, _route(repo, store, config)).deleted == ()
        assert _exists(repo)

    def test_a_keep_then_complete_deletes_nothing(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        _decide(repo, store, _keep(repo, store), decision=DECISION_COMPLETE)
        assert _delete(repo, _route(repo, store, config)).deleted == ()
        assert _exists(repo)
