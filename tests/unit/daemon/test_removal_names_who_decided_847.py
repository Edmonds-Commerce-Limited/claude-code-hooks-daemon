"""The record of a voted removal names the vote that decided it (GitHub #847)."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from tests.unit.core.test_branch_reject import REASONS, _issue, config, repo

from claude_code_hooks_daemon.config.models import BranchRejectConfig
from claude_code_hooks_daemon.core.branch_reject import (
    DECISION_REMOVE,
    TIER_REJECTED_VOTED,
    VOTE_DECIDE,
    RejectStore,
    RemovalApproval,
    Verdict,
)
from claude_code_hooks_daemon.daemon.branch_safety import BranchClassification, _rejected_voted

__all__ = ["config", "repo"]


@pytest.fixture
def concession(repo: Path, config: BranchRejectConfig) -> Verdict:
    return _issue(repo, RejectStore(repo / config.state_dir))


def _detail(verdict: Verdict) -> str:
    approval = RemovalApproval(
        branch=verdict.branch,
        tip=verdict.tip,
        default_sha=verdict.default_sha,
        verdicts=(verdict,),
        reasons=REASONS,
    )
    found = _rejected_voted(BranchClassification(name=verdict.branch), approval)
    assert found.tier == TIER_REJECTED_VOTED
    assert found.detail.endswith(f"; requester's reasons: {REASONS}")
    return found.detail


def test_a_concession_names_the_defender(concession: Verdict) -> None:
    said = _detail(concession)
    assert said.startswith(f"conceded by the defender {concession.reviewer.identity};")


def test_a_decision_at_vote_3_names_the_decider_and_no_concession(concession: Verdict) -> None:
    decided = replace(concession, vote=VOTE_DECIDE, overall=DECISION_REMOVE, items=())
    said = _detail(decided)
    assert said.startswith(f"decided at vote 3 by the decider {concession.reviewer.identity};")
    assert "conceded" not in said
    assert "defender" not in said
