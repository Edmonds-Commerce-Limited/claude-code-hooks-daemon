"""A hook-path batch stays inside the one dispatch budget (Plan 00671).

Outside a ``delete-branch`` ceiling run there is one deadline for the whole batch: the plain
not-merged pass and the holder walk share it, so N branches never take N times the budget.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core import branch_delete_decision
from claude_code_hooks_daemon.core.branch_delete_decision import (
    Scope,
    decide_deletions,
    live_heads,
    proof_run,
)
from tests.unit.core.test_branch_delete_decision import World, git

PLAIN_PASS_SECONDS = 10.0
EPSILON = 1.0
BRANCHES = ["b-one", "b-two", "b-three"]


class _Clock:
    """Moves only when the code under test spends time."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def world(tmp_path: Path) -> World:
    """Two holders and three branches that each change ``shared.txt``."""
    made = World(tmp_path)
    for index in range(2):
        git(made.work, "checkout", "-b", f"holder-{index}", "main")
        (made.work / "shared.txt").write_text(f"holder {index}\n")
        git(made.work, "add", "shared.txt")
        git(made.work, "commit", "-m", f"holder {index}")
        git(made.work, "push", "-u", "origin", f"holder-{index}")
        git(made.work, "checkout", "main")
    for name in BRANCHES:
        git(made.work, "checkout", "-b", name, "main")
        (made.work / "shared.txt").write_text(f"{name}\n")
        git(made.work, "add", "shared.txt")
        git(made.work, "commit", "-m", name)
        git(made.work, "checkout", "main")
    git(made.work, "fetch", "origin", "--prune")
    return made


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    """A clock that each plain not-merged check advances by ``PLAIN_PASS_SECONDS``."""
    fake = _Clock()
    real_plain = branch_delete_decision._plain_not_merged

    def slow_plain(*args: Any, **kwargs: Any) -> Any:
        fake.now += PLAIN_PASS_SECONDS
        return real_plain(*args, **kwargs)

    monkeypatch.setattr(branch_delete_decision, "_plain_not_merged", slow_plain)
    return fake


def test_a_slow_plain_pass_is_no_part_of_the_walks_spent_budget(
    world: World, clock: _Clock
) -> None:
    """In a ceiling run no walked branch is told an earlier branch used the shared budget.

    The plain pass spent 30 s before any walk began; the walk had spent nothing, so a
    branch it cuts is not a victim of "that budget is shared by this batch".
    """
    config = BranchesConfig()
    with proof_run(budget=0.0, ceiling=60.0):
        decisions = decide_deletions(
            world.work,
            config,
            "main",
            BRANCHES,
            scope=Scope.LOCAL,
            live_tips=live_heads(world.work, config.remote),
            refusals=(),
            clock=clock,
        )
    refusals = [decision.refusal or "" for decision in decisions.values()]
    assert all("not proven held" in text for text in refusals)
    assert not any("shared by this batch" in text for text in refusals)


def test_credit_for_pre_walk_time_never_lets_a_walk_run_past_the_ceiling(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each branch spends 10 s before its walk; no holder check starts past the ceiling."""
    ceiling = 2.0
    fake = _Clock()
    walk_began: list[float] = []
    check_starts: list[float] = []
    real_ancestor = branch_delete_decision._is_ancestor
    real_plain = branch_delete_decision._plain_not_merged
    real_inexact = branch_delete_decision._inexact

    def slow_ancestor(*args: Any, **kwargs: Any) -> Any:
        fake.now += PLAIN_PASS_SECONDS
        return real_ancestor(*args, **kwargs)

    def note_plain(*args: Any, **kwargs: Any) -> Any:
        found = real_plain(*args, **kwargs)
        walk_began[:] = [fake.now]  # the last plain check ends where the walks begin
        return found

    def charged(*args: Any, **kwargs: Any) -> Any:
        check_starts.append(fake.now)
        done = real_inexact(*args, **kwargs)
        fake.now += 1.0
        return done

    monkeypatch.setattr(branch_delete_decision, "_is_ancestor", slow_ancestor)
    monkeypatch.setattr(branch_delete_decision, "_plain_not_merged", note_plain)
    monkeypatch.setattr(branch_delete_decision, "_inexact", charged)
    config = BranchesConfig()
    with proof_run(budget=ceiling, ceiling=ceiling):
        decide_deletions(
            world.work,
            config,
            "main",
            BRANCHES,
            scope=Scope.LOCAL,
            live_tips=live_heads(world.work, config.remote),
            refusals=(),
            clock=fake,
        )
    assert walk_began
    assert all(start <= walk_began[0] + ceiling for start in check_starts)


def test_a_hook_path_batch_finishes_within_the_dispatch_budget(world: World, clock: _Clock) -> None:
    config = BranchesConfig()
    decisions = decide_deletions(
        world.work,
        config,
        "main",
        BRANCHES,
        scope=Scope.LOCAL,
        live_tips=live_heads(world.work, config.remote),
        refusals=(),
        clock=clock,
    )
    assert clock.now <= Timeout.CHAIN_DEADLINE_DEFAULT + EPSILON
    assert set(decisions) == set(BRANCHES)
    assert all(not decision.allowed for decision in decisions.values())
