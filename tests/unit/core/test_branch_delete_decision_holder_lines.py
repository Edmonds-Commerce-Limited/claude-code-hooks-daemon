"""``holder_lines`` bounds which remote branch may hold a branch the decision proves (Q33).

A branch checked out, or whose checkout the caller has just removed, needs a holder as
durable as the default: a pushed, declared integration line, never an ordinary branch.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_delete_decision import (
    HOLDER_TIER,
    DeleteDecision,
    Scope,
    decide_deletions,
    declared_line_holder,
    live_heads,
)
from tests.unit.core.test_branch_delete_decision import World, git

_CONFIG = BranchesConfig(integration_lines=["line/*"])


@pytest.fixture
def world(tmp_path: Path) -> World:
    """A fresh world with ``work-1`` pushed and not on main."""
    made = World(tmp_path)
    made.branch("work-1", "main", "x.txt")
    return made


def _decide(world: World, holder_lines: list[str] | None) -> DeleteDecision:
    git(world.work, "fetch", "origin", "--prune")
    return decide_deletions(
        world.work,
        _CONFIG,
        "main",
        ["work-1"],
        scope=Scope.LOCAL,
        live_tips=live_heads(world.work, _CONFIG.remote),
        refusals=(),
        holder_lines=holder_lines,
    )["work-1"]


def test_an_ordinary_holder_is_refused_under_holder_lines(world: World) -> None:
    world.branch("feat-holder", "work-1", "y.txt")
    # The holder tier is the one holder_lines bounds; a branch whose work an ordinary
    # branch holds may still be proven by the separate superseded tier.
    assert _decide(world, _CONFIG.integration_lines).proof != HOLDER_TIER
    held = _decide(world, None)
    assert held.proof == HOLDER_TIER
    assert held.holder == "feat-holder"


def test_a_declared_line_holder_is_allowed_under_holder_lines(world: World) -> None:
    world.branch("line/9", "work-1", "y.txt")
    decision = _decide(world, _CONFIG.integration_lines)
    assert decision.allowed
    assert decision.proof == HOLDER_TIER
    assert decision.holder == "line/9"


def test_an_empty_holder_lines_admits_no_holder(world: World) -> None:
    world.branch("line/9", "work-1", "y.txt")
    assert _decide(world, []).proof != HOLDER_TIER


def test_declared_line_holder_names_only_a_live_declared_line(world: World) -> None:
    tip = git(world.work, "rev-parse", "work-1")
    world.branch("feat-holder", "work-1", "y.txt")
    git(world.work, "fetch", "origin", "--prune")
    live = live_heads(world.work, _CONFIG.remote)
    assert live is not None
    assert declared_line_holder(world.work, _CONFIG, tip, live) is None
    world.branch("line/9", "work-1", "z.txt")
    git(world.work, "fetch", "origin", "--prune")
    live = live_heads(world.work, _CONFIG.remote)
    assert live is not None
    assert declared_line_holder(world.work, _CONFIG, tip, live) == "line/9"
    stale = {**live, "line/9": "0" * 40}
    assert declared_line_holder(world.work, _CONFIG, tip, stale) is None
