"""The plain "not merged" check runs over every branch before any holder walk (Plan 00671).

A cheap answer never waits behind a costly branch: a branch whose commit changes a path no
holder touched is refused as not merged however small the holder budget is, and a branch
the pass answers stays a member of the batch, so it is still never used as a holder.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_delete_decision
from claude_code_hooks_daemon.core.branch_delete_decision import (
    DeleteDecision,
    Scope,
    decide_deletions,
    live_heads,
)
from tests.unit.core.test_branch_delete_decision import World, git

HOLDERS = 8
#: Sorts before ``z-new``, so name order puts the costly branch first.
COSTLY = "a-shared"
CHEAP = "z-new"


class _Clock:
    """Only a finished holder check moves it: one second each."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def _commit(world: World, filename: str, text: str, message: str) -> None:
    (world.work / filename).write_text(text)
    git(world.work, "add", filename)
    git(world.work, "commit", "-m", message)


@pytest.fixture
def world(tmp_path: Path) -> World:
    """Eight holders on ``shared.txt``; ``a-shared`` needs a walk; ``z-new`` is a plain no."""
    made = World(tmp_path)
    for index in range(HOLDERS):
        git(made.work, "checkout", "-b", f"holder-{index}", "main")
        _commit(made, "shared.txt", f"holder {index}\n", f"holder {index}")
        git(made.work, "push", "-u", "origin", f"holder-{index}")
        git(made.work, "checkout", "main")
    git(made.work, "checkout", "-b", COSTLY, "main")
    _commit(made, "shared.txt", "costly\n", COSTLY)
    git(made.work, "checkout", "-b", CHEAP, "main")
    _commit(made, "brand-new.txt", "cheap\n", CHEAP)
    git(made.work, "checkout", "main")
    git(made.work, "fetch", "origin", "--prune")
    return made


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    """A clock that each finished holder check advances by one second."""
    fake = _Clock()
    real_inexact = branch_delete_decision._inexact

    def charged(*args: Any, **kwargs: Any) -> Any:
        done = real_inexact(*args, **kwargs)
        fake.now += 1.0
        return done

    monkeypatch.setattr(branch_delete_decision, "_inexact", charged)
    return fake


def _decide(
    world: World, names: list[str], clock: _Clock, budget: float
) -> dict[str, DeleteDecision]:
    config = BranchesConfig()
    return decide_deletions(
        world.work,
        config,
        "main",
        names,
        scope=Scope.LOCAL,
        live_tips=live_heads(world.work, config.remote),
        refusals=(),
        budget=budget,
        clock=clock,
    )


@pytest.mark.parametrize("budget", [3.0, 0.0], ids=["cuts-the-first-walk", "zero-holder-budget"])
def test_a_plain_no_branch_is_never_refused_for_time(
    world: World, clock: _Clock, budget: float
) -> None:
    decisions = _decide(world, [COSTLY, CHEAP], clock, budget)
    cheap = decisions[CHEAP]
    assert not cheap.allowed
    assert "not merged" in (cheap.refusal or "")
    assert "not yet judged" not in (cheap.refusal or "")
    assert "time budget" not in (cheap.refusal or "")


def test_a_plain_no_branch_holding_a_batch_patch_is_not_that_branchs_holder(
    world: World, clock: _Clock
) -> None:
    """``plain-no`` (pushed) carries ``q``'s patch and a commit on a new path.

    The pass answers ``plain-no``, but it stays a member of the batch, so ``q`` is not
    held by it: the same verdict as when no pass exists.
    """
    git(world.work, "checkout", "-b", "q", "main")
    _commit(world, "q.txt", "q\n", "q")
    git(world.work, "checkout", "-b", "plain-no", "main")
    git(world.work, "cherry-pick", "-x", "refs/heads/q")
    _commit(world, "fresh-path.txt", "fresh\n", "fresh path")
    git(world.work, "push", "-u", "origin", "plain-no")
    git(world.work, "checkout", "main")
    decisions = _decide(world, ["plain-no", "q"], clock, 1000.0)
    assert not decisions["q"].allowed
    assert not decisions["plain-no"].allowed
    assert "plain-no" in (decisions["q"].refusal or "")
