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


def test_a_hook_path_batch_finishes_within_the_dispatch_budget(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = _Clock()
    real_plain = branch_delete_decision._plain_not_merged

    def slow_plain(*args: Any, **kwargs: Any) -> Any:
        clock.now += PLAIN_PASS_SECONDS
        return real_plain(*args, **kwargs)

    monkeypatch.setattr(branch_delete_decision, "_plain_not_merged", slow_plain)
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
