"""``delete-branch`` grows its slice instead of stalling (Plan 00671, slice escalation).

A slice that cut branches and recorded no holder check doubles the next slice's time, from
the hook budget up to ``branches.delete.slice_ceiling_seconds``; a slice that is moving
keeps its time; one at the ceiling that recorded nothing ends the run, and the branches it
left are refused naming the ceiling, never "batch budget". Time is a fake clock that each
step advances, so no test waits.
"""

from __future__ import annotations

import fcntl
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from tests.unit.core.batch_fixture_1039 import BATCH, build_batch_world
from tests.unit.core.test_branch_delete_decision import World, git

from claude_code_hooks_daemon.core import branch_delete_decision
from claude_code_hooks_daemon.core.superseded_proof_records import RECORDS_RELATIVE_PATH
from claude_code_hooks_daemon.daemon import branch_safety
from claude_code_hooks_daemon.daemon.branch_safety import DeletionReport, delete_branches

HOLDERS = 8
NAMES = ["wip-a", "wip-b"]


class _Clock:
    """Only the steps below move it."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    """The fake clock every ``decide_deletions`` call of this module reads."""
    fake = _Clock()
    real = branch_delete_decision.decide_deletions

    def on_clock(*args: Any, **kwargs: Any) -> Any:
        return real(*args, clock=fake, **kwargs)

    monkeypatch.setattr(branch_safety, "decide_deletions", on_clock)
    return fake


def _charge(
    monkeypatch: pytest.MonkeyPatch, clock: _Clock, *, per_check: float, per_branch: float = 0.0
) -> None:
    """Each holder check costs ``per_check`` and each branch decision ``per_branch``.

    The cost is charged BEFORE the work, as real time passes while git runs: a check the
    slice's time cannot hold is cut by the git deadline and records nothing.
    """
    real_cherry = branch_delete_decision._cherry
    real_never = branch_delete_decision.never_a_candidate

    def check(*args: Any, **kwargs: Any) -> Any:
        clock.now += per_check
        return real_cherry(*args, **kwargs)

    def branch(*args: Any, **kwargs: Any) -> Any:
        # The first step of a branch's decision: its fixed cost is inside the decision.
        clock.now += per_branch
        return real_never(*args, **kwargs)

    monkeypatch.setattr(branch_delete_decision, "_cherry", check)
    monkeypatch.setattr(branch_delete_decision, "never_a_candidate", branch)


@pytest.fixture
def budgets(monkeypatch: pytest.MonkeyPatch) -> list[float | None]:
    """The time of each slice, in order."""
    seen: list[float | None] = []
    real = branch_delete_decision.proof_run

    def spy(*args: Any, **kwargs: Any) -> Any:
        seen.append(kwargs.get("budget"))
        return real(*args, **kwargs)

    monkeypatch.setattr(branch_safety, "proof_run", spy)
    return seen


def _commit(world: World, filename: str, text: str, message: str) -> None:
    (world.work / filename).write_text(text)
    git(world.work, "add", filename)
    git(world.work, "commit", "-m", message)


@pytest.fixture
def small_world(tmp_path: Path) -> World:
    """Eight holders on ``shared.txt`` and two branches no holder carries."""
    made = World(tmp_path)
    for index in range(HOLDERS):
        git(made.work, "checkout", "-b", f"holder-{index}", "main")
        _commit(made, "shared.txt", f"holder {index}\n", f"holder {index}")
        git(made.work, "push", "-u", "origin", f"holder-{index}")
        git(made.work, "checkout", "main")
    for name in NAMES:
        git(made.work, "checkout", "-b", name, "main")
        _commit(made, "shared.txt", f"{name}\n", name)
        git(made.work, "checkout", "main")
    git(made.work, "fetch", "origin", "--prune")
    return made


def _run(
    world: World,
    names: list[str],
    *,
    budget: float,
    ceiling: float,
    until_judged: bool = True,
    progress: Callable[[str], None] | None = None,
) -> DeletionReport:
    return delete_branches(
        world.work,
        names,
        protected_ref="origin/main",
        dry_run=True,
        remote="origin",
        skip_refused=True,
        until_judged=until_judged,
        progress=progress,
        slice_budget=budget,
        slice_ceiling=ceiling,
    )


def _details(report: DeletionReport) -> str:
    return " | ".join(f"{c.name}: {c.detail}" for c in report.classifications)


def test_the_task_1_1_fixture_below_the_fixed_cost_has_every_branch_judged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, clock: _Clock
) -> None:
    """A slice shorter than one branch's fixed cost used to stall with branches unjudged."""
    world = build_batch_world(World(tmp_path))
    # One branch's fixed cost (0.02 s) is twice the 0.01 s slice: the first slice records
    # nothing, and only a grown slice holds a branch's fixed cost and some of its checks.
    _charge(monkeypatch, clock, per_check=0.0005, per_branch=0.02)
    report = _run(world, list(BATCH), budget=0.01, ceiling=64.0)
    text = _details(report)
    assert "not yet judged" not in text, text
    assert "time budget" not in text, text
    assert "ceiling" not in text, text


def test_a_branch_needing_more_than_the_ceiling_names_the_ceiling(
    small_world: World, monkeypatch: pytest.MonkeyPatch, clock: _Clock, budgets: list[float | None]
) -> None:
    """One check costs 5 s: no slice up to the 4 s ceiling can hold it."""
    _charge(monkeypatch, clock, per_check=5.0)
    report = _run(small_world, NAMES, budget=2.0, ceiling=4.0)
    text = _details(report)
    assert budgets[:2] == [2.0, 4.0], budgets
    for name in NAMES:
        mine = next(c.detail for c in report.classifications if c.name == name)
        assert name in mine
        assert "unique commit" in mine and "holder(s)" in mine, mine
        assert "ceiling of 4" in mine, mine
        assert "recorded nothing" in mine, mine
    assert "batch budget" not in text and "shared by this batch" not in text, text


def test_a_check_longer_than_the_base_budget_completes_once_the_slice_grows(
    small_world: World, monkeypatch: pytest.MonkeyPatch, clock: _Clock, budgets: list[float | None]
) -> None:
    """A check costs 3 s; the 2 s slice records nothing, the 4 s slice does."""
    _charge(monkeypatch, clock, per_check=3.0)
    report = _run(small_world, NAMES, budget=2.0, ceiling=8.0)
    assert budgets[:2] == [2.0, 4.0], budgets
    assert "not yet judged" not in _details(report)
    assert "ceiling" not in _details(report)


def test_a_slice_that_is_moving_keeps_its_time(
    small_world: World, monkeypatch: pytest.MonkeyPatch, clock: _Clock, budgets: list[float | None]
) -> None:
    """Each 2 s slice records two 1 s checks: it never doubles."""
    _charge(monkeypatch, clock, per_check=1.0)
    report = _run(small_world, NAMES, budget=2.5, ceiling=40.0)
    assert set(budgets) == {2.5}, budgets
    assert len(budgets) >= 3, budgets
    assert "not yet judged" not in _details(report)


def test_the_lock_is_not_held_across_a_slice_boundary(
    small_world: World, monkeypatch: pytest.MonkeyPatch, clock: _Clock
) -> None:
    """Between two slices the records lock is free: another process could take it."""
    _charge(monkeypatch, clock, per_check=1.0)
    lock_path = small_world.work / RECORDS_RELATIVE_PATH
    lock_path = lock_path.with_name(lock_path.name + ".lock")
    free: list[bool] = []

    def probe(_line: str) -> None:
        with lock_path.open("a", encoding="utf-8") as handle:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                free.append(False)
            else:
                free.append(True)
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    _run(small_world, NAMES, budget=2.5, ceiling=40.0, progress=probe)
    assert len(free) >= 2
    assert all(free), free


def test_a_hook_call_stays_one_slice(
    small_world: World, monkeypatch: pytest.MonkeyPatch, clock: _Clock, budgets: list[float | None]
) -> None:
    """Without ``until_judged`` the run is one slice at the base budget, never grown."""
    _charge(monkeypatch, clock, per_check=3.0)
    report = _run(small_world, NAMES, budget=2.0, ceiling=8.0, until_judged=False)
    assert budgets == [2.0], budgets
    assert "not yet judged" in _details(report)
