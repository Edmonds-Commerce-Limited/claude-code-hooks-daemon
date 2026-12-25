"""What may stand above merged work without holding any of its own (GitHub #1174, #887)."""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.landed_top import LandedTop, landed_top
from tests.unit.core.test_branch_delete_decision import World, git

_SHORT = 12


@pytest.fixture
def world(tmp_path: Path) -> World:
    """Two topics, ``one`` and ``two``, both merged into main."""
    made = World(tmp_path)
    for name in ("one", "two"):
        made.branch(name, "main", f"{name}.txt")
    git(made.work, "checkout", "main")
    for name in ("one", "two"):
        git(made.work, "merge", "--no-ff", "-m", f"merge {name}", name)
    git(made.work, "checkout", "--detach", "one")
    return made


def _tip(world: World, ref: str = "HEAD") -> str:
    return str(git(world.work, "rev-parse", ref)).strip()


def _read(world: World, *, merges: bool = True) -> LandedTop | None:
    return landed_top(world.work, _tip(world), "main", merges=merges)


def _empty(world: World) -> None:
    git(world.work, "commit", "--allow-empty", "-m", "park")


def test_a_merged_tip_has_nothing_above_it(world: World) -> None:
    assert _read(world) is None


def test_empty_commits_are_counted(world: World) -> None:
    merged = _tip(world)
    _empty(world)
    _empty(world)
    found = _read(world, merges=False)
    assert found == LandedTop(tip=_tip(world), merged=(merged,), empties=2)
    assert found is not None
    assert found.words() == (
        f"{merged[:_SHORT]} merged, with 2 empty commits above it ({_tip(world)[:_SHORT]})"
    )


def test_a_clean_merge_of_merged_commits_is_named(world: World) -> None:
    sides = (_tip(world, "one"), _tip(world, "two"))
    git(world.work, "merge", "--no-ff", "-m", "bring in two", "two")
    found = _read(world)
    assert found == LandedTop(_tip(world), sides, 0, merge=_tip(world))
    assert found is not None
    assert found.words() == (
        f"{_tip(world)[:_SHORT]} is a clean merge of {sides[0][:_SHORT]} and "
        f"{sides[1][:_SHORT]}, both merged"
    )


def test_a_clean_merge_below_an_empty_commit_is_named(world: World) -> None:
    git(world.work, "merge", "--no-ff", "-m", "bring in two", "two")
    merge = _tip(world)
    _empty(world)
    found = _read(world)
    assert found is not None
    assert found.words().startswith(f"{merge[:_SHORT]} is a clean merge of ")
    assert found.words().endswith(f"with 1 empty commit above it ({_tip(world)[:_SHORT]})")


def test_a_merge_counts_only_when_asked_for(world: World) -> None:
    git(world.work, "merge", "--no-ff", "-m", "bring in two", "two")
    assert _read(world, merges=False) is None


def test_a_merge_with_an_edit_of_its_own_is_work(world: World) -> None:
    git(world.work, "merge", "--no-ff", "--no-commit", "two")
    world.commit("extra.txt")
    assert _read(world) is None


def test_a_merge_of_an_unmerged_side_is_work(world: World) -> None:
    world.commit("late.txt")
    git(world.work, "merge", "--no-ff", "-m", "bring in two", "two")
    assert _read(world) is None


def test_an_unreadable_base_is_no_proof(world: World) -> None:
    _empty(world)
    assert landed_top(world.work, _tip(world), "no-such-ref", merges=True) is None
