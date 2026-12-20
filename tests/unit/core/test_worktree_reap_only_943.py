"""`only` keeps an unrelated worktree's proofs from running at all (#943)."""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.worktree_reaping import (
    LandedProof,
    collect_worktree_states,
)
from tests.unit.core.test_branch_delete_decision import World, git

_OLD_SECONDS = 100_000.0


@pytest.fixture
def world(tmp_path: Path) -> World:
    """A world with two diverged branches, each checked out in its own worktree."""
    made = World(tmp_path)
    made.branch("feat-a", "main", "a.txt")
    made.branch("feat-b", "main", "b.txt")
    for name in ("feat-a", "feat-b"):
        git(made.work, "worktree", "add", str(made.work / "untracked" / "worktrees" / name), name)
    git(made.work, "fetch", "origin", "--prune")
    return made


def _collect(world: World, only: tuple[str, ...]) -> tuple[list[str], list[str]]:
    asked: list[str] = []

    def landed(branch: str) -> LandedProof | None:
        asked.append(branch)
        return None

    states = collect_worktree_states(
        world.work,
        "origin/main",
        landed_fn=landed,
        age_fn=lambda _path: _OLD_SECONDS,
        only=only,
    )
    return [s.name for s in states if s.branch in ("feat-a", "feat-b")], asked


def test_only_skips_every_other_worktree_before_any_proof(world: World) -> None:
    names, asked = _collect(world, ("feat-a",))
    assert names == ["feat-a"]
    assert asked == ["feat-a"]


def test_empty_only_still_evaluates_every_worktree(world: World) -> None:
    names, asked = _collect(world, ())
    assert sorted(names) == ["feat-a", "feat-b"]
    assert sorted(asked) == ["feat-a", "feat-b"]


def test_an_only_name_matching_nothing_returns_no_worktree_state(world: World) -> None:
    names, asked = _collect(world, ("nope",))
    assert names == []
    assert asked == []
