"""A merged branch with empty-tree commits on top is reapable from its clean worktree (Plan 00666)."""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_park import _write_park_commit
from claude_code_hooks_daemon.core.worktree_reaping import (
    WorktreeState,
    collect_worktree_states,
    landed_proof_fn,
    reap_problems,
)
from tests.unit.core.test_branch_delete_decision import World, git

_CONFIG = BranchesConfig(default="main")
_TARGETS = ("origin/main", "main")
_OLD_SECONDS = 100_000.0


@pytest.fixture
def world(tmp_path: Path) -> World:
    """A fresh world whose work clone has a committer identity (park commits need one)."""
    made = World(tmp_path)
    git(made.work, "config", "user.name", "t")
    git(made.work, "config", "user.email", "t@example.invalid")
    return made


def _state(world: World, name: str) -> WorktreeState:
    where = world.work / "untracked" / "worktrees" / name
    git(world.work, "worktree", "add", str(where), name)
    git(world.work, "fetch", "origin", "--prune")
    landed = landed_proof_fn(world.work, _TARGETS, config=_CONFIG)
    states = collect_worktree_states(
        world.work, "origin/main", landed_fn=landed, age_fn=lambda _path: _OLD_SECONDS
    )
    return next(state for state in states if state.branch == name)


def _merged_with_park_marker(world: World, name: str) -> None:
    world.branch(name, "main", f"{name}.txt")
    world.merge_to_main(name)
    tip = git(world.work, "rev-parse", name)
    marker = _write_park_commit(world.work, tip, "waiting on review", clear=False)
    git(world.work, "update-ref", f"refs/heads/{name}", marker)
    git(world.work, "push", "origin", name)


def test_a_merged_branch_with_a_park_marker_is_reapable(world: World) -> None:
    _merged_with_park_marker(world, "done")
    state = _state(world, "done")
    assert state.commits_ahead_of_base == 1
    assert state.landed_at_tip()
    assert reap_problems(state) == ()


def test_a_merged_branch_with_an_empty_commit_is_reapable(world: World) -> None:
    world.branch("done", "main", "done.txt")
    world.merge_to_main("done")
    git(world.work, "checkout", "done")
    git(world.work, "commit", "--allow-empty", "-m", "nothing")
    git(world.work, "push", "origin", "done")
    git(world.work, "checkout", "main")
    assert reap_problems(_state(world, "done")) == ()


def test_a_content_commit_over_merged_work_is_still_kept(world: World) -> None:
    world.branch("done", "main", "done.txt")
    world.merge_to_main("done")
    git(world.work, "checkout", "done")
    world.commit("late.txt")
    git(world.work, "push", "origin", "done")
    git(world.work, "checkout", "main")
    assert reap_problems(_state(world, "done"))
