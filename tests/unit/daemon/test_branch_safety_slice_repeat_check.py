"""A slice that only repeats a known holder check is not progress (Plan 00671 review).

A holder that covered a commit is a hint: it is checked live again in every slice. That
repeat must not count as a recorded check, or a run with covering holders and one holder
too slow for any slice never doubles its slice and never reaches the ceiling.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest
from tests.unit.core.test_branch_delete_decision import World, git

from claude_code_hooks_daemon.core import branch_delete_decision
from claude_code_hooks_daemon.core.superseded_proof_records import ProofRecords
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
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    covering: list[str],
    *,
    flush_fails: bool = False,
    refs_none: bool = False,
    always_progress: bool = False,
    progress_at_ceiling: bool = False,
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
    if flush_fails:
        # The OSError path of ``flush`` logs and returns: nothing reaches the disk, so no
        # slice ever reads a record. A bound that rests on the file would never trip.
        monkeypatch.setattr(ProofRecords, "flush", lambda self, *, live_tips: None)
        monkeypatch.setattr(branch_safety, "MAX_PROOF_SLICES", 12)
    if refs_none:
        real_refs = branch_delete_decision._refs

        def refs(*args: Any, **kwargs: Any) -> Any:
            # None only for the flush's read of the live refs: the flush then skips.
            if sys._getframe(1).f_code.co_name == "_flush_records":
                return None
            return real_refs(*args, **kwargs)

        monkeypatch.setattr(branch_delete_decision, "_refs", refs)
        monkeypatch.setattr(branch_safety, "MAX_PROOF_SLICES", 40)
    if always_progress:
        # A progress accounting that is wrong in the worst way: every slice "moved".
        def always(_key: Any) -> None:
            run = branch_delete_decision._RUN.get()
            assert run is not None
            run.recorded += 1

        monkeypatch.setattr(branch_delete_decision, "_note_recorded", always)
        monkeypatch.setattr(branch_safety, "MAX_PROOF_SLICES", 40)
    if progress_at_ceiling:
        # Holders that keep moving: every check in a slice at the ceiling is new to the run,
        # so the slice records progress for the branch although it still never settles.
        real_note = branch_delete_decision._note_recorded
        counter = {"n": 0}

        def moving(key: tuple[str, str, str, str]) -> None:
            run = branch_delete_decision._RUN.get()
            assert run is not None
            if run.budget is not None and run.budget >= CEILING:
                counter["n"] += 1
                key = (key[0], key[1], f"{key[2]}-moved-{counter['n']}", key[3])
            real_note(key)

        monkeypatch.setattr(branch_delete_decision, "_note_recorded", moving)
        monkeypatch.setattr(branch_safety, "MAX_PROOF_SLICES", 40)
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


@pytest.mark.parametrize(
    ("covering", "flush_fails"),
    [(["a.txt"], False), (["a.txt", "b.txt"], False), (["a.txt"], True)],
    ids=["one", "two", "one-and-the-records-never-reach-disk"],
)
def test_a_repeated_hint_check_is_not_progress_so_the_ceiling_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, covering: list[str], flush_fails: bool
) -> None:
    """Covering holders re-checked each slice do not stop the slice growing to the ceiling."""
    report, budgets = _run_with_holders(tmp_path, monkeypatch, covering, flush_fails=flush_fails)
    assert budgets == [BUDGET, BUDGET, CEILING, CEILING], budgets
    assert len(budgets) <= MOST_SLICES, budgets
    detail = next(c.detail for c in report.classifications if c.name == "wip")
    assert "wip" in detail and "ceiling of 4" in detail, detail
    assert f"{len(covering) + 1} unique commit(s), 0 merge(s), {len(covering) + 2} holder(s)" in (
        detail
    ), detail


@pytest.mark.parametrize(
    "injection",
    [{"flush_fails": True}, {"refs_none": True}],
    ids=["flush-fails", "refs-none"],
)
def test_the_slice_bound_ends_a_run_whatever_the_progress_accounting_says(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, injection: dict[str, bool]
) -> None:
    """Every slice counts as progress, yet the run ends within 2 x pairs + 3 slices."""
    report, budgets = _run_with_holders(
        tmp_path, monkeypatch, ["a.txt"], always_progress=True, **injection
    )
    pairs = 3  # wip against main, h-0 and h-1
    assert len(budgets) <= 2 * pairs + 3, budgets
    detail = next(c.detail for c in report.classifications if c.name == "wip")
    # A run that progressed in every slice can still reach the bound, so the refusal says
    # the branch was not settled and how many slices the bound allowed, never "no progress".
    assert "wip" in detail, detail
    assert (
        f"was not settled within this run's slice bound ({len(budgets)} slices)" in detail
    ), detail
    assert "made no progress" not in detail, detail
    assert "2 unique commit(s), 0 merge(s), 3 holder(s)" in detail, detail
    assert "time" not in detail and "ceiling" not in detail, detail


def test_a_branch_that_kept_recording_at_the_ceiling_gets_the_bound_wording(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ceiling wording says nothing was recorded; a run that progressed there is not that."""
    report, budgets = _run_with_holders(tmp_path, monkeypatch, ["a.txt"], progress_at_ceiling=True)
    assert CEILING in budgets, budgets
    detail = next(c.detail for c in report.classifications if c.name == "wip")
    assert (
        f"was not settled within this run's slice bound ({len(budgets)} slices)" in detail
    ), detail
    assert "ceiling" not in detail and "recorded nothing" not in detail, detail


def test_a_large_batch_is_never_refused_for_its_size(tmp_path: Path) -> None:
    """Twelve branches one holder carries: judged normally, no slice-bound refusal."""
    world = World(tmp_path)
    names = [f"w-{i}" for i in range(12)]
    git(world.work, "checkout", "-b", "holder", "main")
    for name in names:
        world.commit(f"{name}.txt")
    git(world.work, "push", "-u", "origin", "holder")
    git(world.work, "checkout", "main")
    for name in names:
        world.branch(name, "main", f"{name}.txt")
    git(world.work, "fetch", "origin", "--prune")
    report = delete_branches(
        world.work,
        names,
        protected_ref="origin/main",
        dry_run=True,
        remote="origin",
        skip_refused=True,
        until_judged=True,
    )
    text = " | ".join(c.detail for c in report.classifications)
    assert "slice bound" not in text, text
    assert "not yet judged" not in text, text
