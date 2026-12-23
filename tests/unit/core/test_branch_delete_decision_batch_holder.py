"""A refusal caused only by a holder in the same run names that holder (issue #779).

A branch and its only holder are never deleted together, so a batch can refuse a name that
the same name alone would pass. The verdicts are deliberate; the refusal must say why and
what to run instead.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_delete_decision
from claude_code_hooks_daemon.core.branch_delete_decision import (
    DeleteDecision,
    Scope,
    decide_deletions,
    live_heads,
)
from claude_code_hooks_daemon.core.superseded_proof_records import RECORDS_RELATIVE_PATH
from tests.unit.core.test_branch_delete_decision import World, git
from tests.unit.core.test_branch_delete_decision_superseded import _hold

_TOGETHER = "never deleted together"


@pytest.fixture
def world(tmp_path: Path) -> World:
    """A fresh world."""
    return World(tmp_path)


def test_a_cherry_picked_holder_in_the_batch_is_named_in_the_remote_refusal(
    world: World,
) -> None:
    world.branch("backup-1", "main", "x.txt")
    _hold(world, "backup-2", "backup-1")
    both = world.decide(["backup-1", "backup-2"], Scope.REMOTE)
    assert not both["backup-1"].allowed
    assert not both["backup-2"].allowed
    refusal = both["backup-1"].refusal or ""
    assert "backup-2" in refusal
    assert _TOGETHER in refusal
    assert "delete backup-1 on its own and keep backup-2" in refusal
    assert "nor held by a declared" not in refusal
    # Alone, the holder survives, so backup-1 goes; backup-2 has work nothing else holds.
    assert world.decide(["backup-1"], Scope.REMOTE)["backup-1"].allowed
    alone = world.decide(["backup-2"], Scope.REMOTE)["backup-2"]
    assert not alone.allowed
    assert _TOGETHER not in (alone.refusal or "")


def test_a_holder_by_ancestry_in_the_batch_is_named_in_the_local_refusal(world: World) -> None:
    world.branch("backup-1", "main", "x.txt")
    world.branch("backup-2", "backup-1", "y.txt")
    both = world.decide(["backup-1", "backup-2"], Scope.LOCAL)
    refusal = both["backup-1"].refusal or ""
    assert "backup-2" in refusal
    assert _TOGETHER in refusal
    assert world.decide(["backup-1"], Scope.LOCAL)["backup-1"].allowed


def test_a_release_branch_holder_in_the_batch_is_named_in_the_remote_refusal(
    world: World,
) -> None:
    world.branch("backup-1", "main", "x.txt")
    world.branch("release/9", "backup-1", "y.txt")
    both = world.decide(["backup-1", "release/9"], Scope.REMOTE)
    refusal = both["backup-1"].refusal or ""
    assert "release/9" in refusal
    assert _TOGETHER in refusal
    assert world.decide(["backup-1"], Scope.REMOTE)["backup-1"].allowed


def test_a_name_no_batch_member_holds_keeps_the_plain_remote_wording(world: World) -> None:
    world.branch("lonely", "main", "x.txt")
    world.branch("other", "main", "z.txt")
    both = world.decide(["lonely", "other"], Scope.REMOTE)
    refusal = both["lonely"].refusal or ""
    assert _TOGETHER not in refusal
    assert "neither merged into the default nor held by" in refusal


class _TickClock:
    """A fake clock that moves one unit on every reading."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        self.now += 1.0
        return self.now


def _decide_ticking(world: World, names: list[str], budget: float) -> dict[str, DeleteDecision]:
    git(world.work, "fetch", "origin", "--prune")
    # Each budget is judged cold: saved holder checks would let a later run go further.
    (world.work / RECORDS_RELATIVE_PATH).unlink(missing_ok=True)
    config = BranchesConfig()
    return decide_deletions(
        world.work,
        config,
        "main",
        names,
        scope=Scope.REMOTE,
        live_tips=live_heads(world.work, config.remote),
        refusals=(),
        clock=_TickClock(),
        budget=budget,
    )


def test_the_wording_search_never_spends_a_later_names_budget(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.branch("a-held", "main", "x.txt")
    _hold(world, "b-holder", "a-held")
    world.branch("zfeat", "main", "z.txt")
    _hold(world, "other", "zfeat")
    names = ["a-held", "b-holder", "zfeat"]
    reached_wording = False
    # The plain pass shares the batch deadline on this hook path, so the wording search is
    # reached only from about 60 s; the low budgets stay in the sweep because the verdicts
    # must also match where branches fall to out-of-time on that shared deadline.
    for budget in range(30, 110):
        with_wording = _decide_ticking(world, names, float(budget))
        with monkeypatch.context() as patch:
            patch.setattr(branch_delete_decision, "_batch_holder", lambda *a, **k: None)
            plain = _decide_ticking(world, names, float(budget))
        assert {n: d.allowed for n, d in with_wording.items()} == {
            n: d.allowed for n, d in plain.items()
        }, budget
        reached_wording = reached_wording or _TOGETHER in (with_wording["a-held"].refusal or "")
    assert reached_wording
    assert _decide_ticking(world, names, 400.0)["zfeat"].allowed


def test_the_batch_holder_search_does_not_change_any_verdict(world: World) -> None:
    world.branch("backup-1", "main", "x.txt")
    _hold(world, "backup-2", "backup-1")
    git(world.work, "checkout", "main")
    both = world.decide(["backup-1", "backup-2"], Scope.REMOTE)
    assert [d.allowed for d in both.values()] == [False, False]
    assert all(d.unproven for d in both.values())
