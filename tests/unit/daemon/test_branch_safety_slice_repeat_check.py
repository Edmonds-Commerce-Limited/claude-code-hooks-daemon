"""A slice that only repeats a known holder check is not progress (Plan 00671 review).

A holder that covered a commit is a hint: it is checked live again in every slice. That
repeat must not count as a recorded check, or a run with covering holders and one holder
too slow for any slice never doubles its slice and never reaches the ceiling.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.unit.core.test_branch_delete_decision import World, git

from claude_code_hooks_daemon.core import branch_delete_decision
from claude_code_hooks_daemon.daemon import branch_safety
from claude_code_hooks_daemon.daemon.branch_safety import DeletionReport, delete_branches

SLOW_COST = 1000.0
COVERING_COST = 0.5
BUDGET = 2.0
CEILING = 4.0
#: Slice 1 records the covering holders (progress, so the same budget again); slice 2 only
#: repeats them (no progress, so the budget doubles to the ceiling); slice 3 at the ceiling
#: ends the run; a fourth is the live re-read the loop takes at the end.
MOST_SLICES = 4


class _Clock:
    """Only the steps below move it."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def _run_with_holders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, covering: list[str]
) -> tuple[DeletionReport, list[float | None]]:
    """``wip`` holds one file per name in ``covering`` plus ``slow.txt``.

    Each covering holder carries one of the commits and costs 0.5 s to check, so it fits a
    slice; the slow holder, which carries the last commit and costs far more than the
    ceiling, is cut by every slice.
    """
    world = World(tmp_path)
    files = [*covering, "slow.txt"]
    for index, filename in enumerate(files):
        world.branch(f"h-{index}", "main", filename)
    git(world.work, "checkout", "-b", "wip", "main")
    for filename in files:
        world.commit(filename)
    git(world.work, "checkout", "main")
    git(world.work, "fetch", "origin", "--prune")
    cheap = {git(world.work, "rev-parse", "origin/main"): 0.0}
    cheap.update(
        {git(world.work, "rev-parse", f"origin/h-{i}"): COVERING_COST for i in range(len(covering))}
    )

    clock = _Clock()
    real_decide = branch_delete_decision.decide_deletions

    def on_clock(*args: Any, **kwargs: Any) -> Any:
        return real_decide(*args, clock=clock, **kwargs)

    monkeypatch.setattr(branch_safety, "decide_deletions", on_clock)
    real_cherry = branch_delete_decision._cherry

    def charged(repo: Path, upstream: str, tip: str) -> Any:
        clock.now += cheap.get(upstream, SLOW_COST)
        return real_cherry(repo, upstream, tip)

    monkeypatch.setattr(branch_delete_decision, "_cherry", charged)
    budgets: list[float | None] = []
    real_run = branch_delete_decision.proof_run

    def spy(*args: Any, **kwargs: Any) -> Any:
        budgets.append(kwargs.get("budget"))
        return real_run(*args, **kwargs)

    monkeypatch.setattr(branch_safety, "proof_run", spy)
    report = delete_branches(
        world.work,
        ["wip"],
        protected_ref="origin/main",
        dry_run=True,
        remote="origin",
        skip_refused=True,
        until_judged=True,
        slice_budget=BUDGET,
        slice_ceiling=CEILING,
    )
    return report, budgets


@pytest.mark.parametrize("covering", [["a.txt"], ["a.txt", "b.txt"]], ids=["one", "two"])
def test_a_repeated_hint_check_is_not_progress_so_the_ceiling_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, covering: list[str]
) -> None:
    """Covering holders re-checked each slice do not stop the slice growing to the ceiling."""
    report, budgets = _run_with_holders(tmp_path, monkeypatch, covering)
    assert budgets == [BUDGET, BUDGET, CEILING, CEILING], budgets
    assert len(budgets) <= MOST_SLICES, budgets
    detail = next(c.detail for c in report.classifications if c.name == "wip")
    assert "wip" in detail and "ceiling of 4" in detail, detail
    assert f"{len(covering) + 1} unique commit(s), 0 merge(s), {len(covering) + 2} holder(s)" in (
        detail
    ), detail
