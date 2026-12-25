"""``delete-branch`` takes the next slice itself until every branch is judged (Plan 00671).

One slice is one ``decide_deletions`` budget. A batch that does not fit in one is finished
by running slices back to back, each continuing from the holder checks the last recorded,
with the progress printed after each. A run that stops early says how far it got and that
a re-run continues, rather than that it ran out of time.
"""

from __future__ import annotations

from functools import partial
from pathlib import Path
from typing import Any

import pytest
from tests.unit.core.test_branch_delete_decision import World, git

from claude_code_hooks_daemon.core import branch_delete_decision
from claude_code_hooks_daemon.daemon import branch_safety
from claude_code_hooks_daemon.daemon.branch_safety import DeletionReport, delete_branches

HOLDERS = 8
NAMES = ["wip-a", "wip-b", "wip-c"]


class _Clock:
    """Only a finished holder check moves it: one second each."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def world(tmp_path: Path) -> World:
    """A fresh world with holders and three branches no holder carries."""
    made = World(tmp_path)
    for index in range(HOLDERS):
        git(made.work, "checkout", "-b", f"holder-{index}", "main")
        (made.work / "shared.txt").write_text(f"holder {index}\n")
        git(made.work, "add", "shared.txt")
        git(made.work, "commit", "-m", f"holder {index}")
        git(made.work, "push", "-u", "origin", f"holder-{index}")
        git(made.work, "checkout", "main")
    for name in NAMES:
        git(made.work, "checkout", "-b", name, "main")
        (made.work / "shared.txt").write_text(f"{name}\n")
        git(made.work, "add", "shared.txt")
        git(made.work, "commit", "-m", name)
        git(made.work, "checkout", "main")
    return made


@pytest.fixture(autouse=True)
def small_slices(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every slice is five seconds on a clock that a finished holder check advances."""
    clock = _Clock()
    real_inexact = branch_delete_decision._inexact

    def charged(*args: Any, **kwargs: Any) -> Any:
        done = real_inexact(*args, **kwargs)
        clock.now += 1.0
        return done

    real_decide = branch_delete_decision.decide_deletions
    monkeypatch.setattr(branch_delete_decision, "_inexact", charged)
    monkeypatch.setattr(branch_safety, "decide_deletions", partial(real_decide, clock=clock))


def _run(world: World, **kwargs: Any) -> DeletionReport:
    git(world.work, "fetch", "origin", "--prune")
    return delete_branches(
        world.work,
        NAMES,
        protected_ref="origin/main",
        dry_run=True,
        remote="origin",
        skip_refused=True,
        slice_budget=5.0,
        slice_ceiling=5.0,
        **kwargs,
    )


def _details(report: DeletionReport) -> str:
    return " | ".join(c.detail for c in report.classifications)


def test_one_slice_alone_leaves_branches_unjudged_and_says_a_rerun_continues(
    world: World,
) -> None:
    report = _run(world)
    text = _details(report)
    assert "not yet judged" in text
    assert "a re-run continues" in text


def test_until_judged_runs_slices_back_to_back_and_reports_progress(world: World) -> None:
    lines: list[str] = []
    report = _run(world, until_judged=True, progress=lines.append)
    assert "not yet judged" not in _details(report)
    assert len(lines) >= 2, lines
    assert all("of 3 branches" in line and "holder checks" in line for line in lines)
    assert lines[-1].startswith("judged 3 of 3 branches"), lines
    assert all(c.refusal is None or c.tier for c in report.classifications) or report.refused


def test_each_line_names_the_branches_its_slice_settled(world: World) -> None:
    """A run ended by a time limit has said which verdicts it reached (GitHub #818)."""
    lines: list[str] = []
    report = _run(world, until_judged=True, progress=lines.append)
    verdicts = {c.name: c.refusal or c.tier for c in report.classifications}
    settled = [part for line in lines for part in line.partition("; settled: ")[2].split(", ")]
    assert sorted(part for part in settled if part) == sorted(
        f"{name} ({verdicts[name]})" for name in NAMES
    )
    assert "settled" not in lines[0], "the first slice is too short for one branch"


def test_a_slice_that_records_nothing_stops_the_loop(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No progress means nothing more a re-run would do: stop instead of looping forever."""
    monkeypatch.setattr(branch_delete_decision, "_note_recorded", lambda _key: None)
    lines: list[str] = []
    report = _run(world, until_judged=True, progress=lines.append)
    assert len(lines) <= 2
    assert report.classifications
