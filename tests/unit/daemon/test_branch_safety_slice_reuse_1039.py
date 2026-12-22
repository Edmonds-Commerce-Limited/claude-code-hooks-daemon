"""A run reuses its admission across slices, and its last slice reads it live (Plan 00671).

Slices of one ``delete-branch`` run may reuse the tracking snapshot and the remote
listing the first slice read, but only to order and choose holder checks. The last slice
of a run re-reads both live, so every verdict rests on admission read after the last
change: a holder that moved or vanished between slices is judged on its live state.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from tests.unit.core.test_branch_delete_decision import World, git

from claude_code_hooks_daemon.core import branch_delete_decision
from claude_code_hooks_daemon.daemon import branch_safety
from claude_code_hooks_daemon.daemon.branch_safety import (
    TIER_REMOTE_HELD,
    DeletionReport,
    delete_branches,
)

HOLDERS = 8
NOT_HELD = ["wip-a", "wip-b", "wip-c"]


class _Clock:
    """Only a finished holder check moves it: one second each."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def _commit_file(world: World, filename: str, text: str, message: str) -> None:
    (world.work / filename).write_text(text)
    git(world.work, "add", filename)
    git(world.work, "commit", "-m", message)


def _own_branch(world: World, name: str, filename: str) -> None:
    """``name``: one local commit adding ``filename``; not pushed."""
    git(world.work, "checkout", "-b", name, "main")
    _commit_file(world, filename, f"{name}\n", name)
    git(world.work, "checkout", "main")


def _carry(world: World, holder: str, branch: str) -> None:
    """Push ``holder`` as main plus a cherry-pick of ``branch``'s commit, server and local."""
    git(world.work, "checkout", "-B", holder, "main")
    git(world.work, "cherry-pick", "-x", f"refs/heads/{branch}")
    git(world.work, "push", "--force", "origin", holder)
    git(world.work, "checkout", "main")


@pytest.fixture
def world(tmp_path: Path) -> World:
    """Eight holders on ``shared.txt``, three branches nobody holds and ``held-x``.

    ``held-x`` is carried by ``carrier`` from the start; ``late`` is carried by nobody.
    """
    made = World(tmp_path)
    for index in range(HOLDERS):
        git(made.work, "checkout", "-b", f"holder-{index}", "main")
        _commit_file(made, "shared.txt", f"holder {index}\n", f"holder {index}")
        git(made.work, "push", "-u", "origin", f"holder-{index}")
        git(made.work, "checkout", "main")
    for name in NOT_HELD:
        git(made.work, "checkout", "-b", name, "main")
        _commit_file(made, "shared.txt", f"{name}\n", name)
        git(made.work, "checkout", "main")
    _own_branch(made, "held-x", "x.txt")
    _own_branch(made, "late", "late.txt")
    _carry(made, "carrier", "held-x")
    git(made.work, "fetch", "origin", "--prune")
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


def _run(world: World, between: Callable[[], object] | None = None) -> DeletionReport:
    """A dry-run ``until_judged`` batch; ``between`` runs once, after the first slice."""
    fired: list[bool] = []

    def progress(_line: str) -> None:
        if between is not None and not fired:
            fired.append(True)
            between()

    return delete_branches(
        world.work,
        [*NOT_HELD, "held-x", "late"],
        protected_ref="origin/main",
        dry_run=True,
        remote="origin",
        skip_refused=True,
        until_judged=True,
        progress=progress,
        slice_budget=5.0,
        slice_ceiling=5.0,
    )


def _tier(report: DeletionReport, name: str) -> str | None:
    return next(c.tier for c in report.classifications if c.name == name)


def test_an_untouched_world_holds_held_x_on_the_remote(world: World) -> None:
    assert _tier(_run(world), "held-x") == TIER_REMOTE_HELD


def test_a_holder_deleted_on_the_server_between_slices_proves_nothing(world: World) -> None:
    """The carrier is gone on the server by the last slice: nothing is held on its say-so."""
    report = _run(world, lambda: git(world.origin, "update-ref", "-d", "refs/heads/carrier"))
    assert _tier(report, "held-x") != TIER_REMOTE_HELD


def test_a_holder_force_moved_on_the_server_between_slices_proves_nothing(
    world: World,
) -> None:
    """The carrier's server tip moves off the patch; the local tracking ref is stale."""
    main = git(world.origin, "rev-parse", "refs/heads/main")
    report = _run(world, lambda: git(world.origin, "update-ref", "refs/heads/carrier", main))
    assert _tier(report, "held-x") != TIER_REMOTE_HELD


def test_a_holder_that_gains_the_patch_between_slices_is_judged_live(world: World) -> None:
    """``holder-3`` takes ``late``'s commit and is fetched: the last slice admits it."""

    def move() -> None:
        _carry(world, "holder-3", "late")
        git(world.work, "fetch", "origin", "--prune")

    assert _tier(_run(world, move), "late") == TIER_REMOTE_HELD


def test_the_checkouts_and_listing_are_read_only_by_the_live_slices(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first and the last slice read admission; the slices between reuse it."""
    reads: list[str] = []
    real_checkouts = branch_delete_decision._checkouts

    def counted(repo: Path) -> Any:
        reads.append("checkouts")
        return real_checkouts(repo)

    monkeypatch.setattr(branch_delete_decision, "_checkouts", counted)
    lines: list[str] = []
    delete_branches(
        world.work,
        [*NOT_HELD, "held-x", "late"],
        protected_ref="origin/main",
        dry_run=True,
        remote="origin",
        skip_refused=True,
        until_judged=True,
        progress=lines.append,
        slice_budget=5.0,
        slice_ceiling=5.0,
    )
    assert len(lines) >= 3, lines
    assert len(reads) <= 2, reads
