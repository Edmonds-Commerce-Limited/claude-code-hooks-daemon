"""Pin: the only delete tier that removes work no proof clears is ``rejected-voted``.

Plan 00637 Task 4.9 (THREE-VOTE-REMOVAL.md D1-D4, D8). Every ``TIER_*`` constant the delete path
can report is enumerated here, so a tier added later fails this file until it is classified.
Behaviour is then pinned through ``delete_branches``: with no vote the unproven branch
survives; vote 1 plus a concession, or vote 3 ``remove``, deletes it as ``rejected-voted``;
a keep with no decider, a keep then ``complete`` and a request with no reasons do not.
"""

from __future__ import annotations

import json
from pathlib import Path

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
    def test_only_rejected_voted_deletes_without_a_proof(self, tier: str) -> None:
        safe = BranchClassification(name="x", tier=tier).is_safe
        assert safe is (tier in PROOF_TIERS)
        unproven_deleters = {
            t for t in _all_tiers() if t not in PROOF_TIERS and t not in NON_DELETING_TIERS
        }
        assert unproven_deleters == {TIER_REJECTED_VOTED}

    def test_the_voted_tier_is_not_a_proof_tier(self) -> None:
        """It is reached only through the route, never from a classification alone."""
        assert TIER_REJECTED_VOTED not in PROOF_TIERS
        assert BranchClassification(name="x", tier=TIER_REJECTED_VOTED).is_safe is False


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
