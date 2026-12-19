"""``empty_top_run`` walks the range only when the tip commit itself is empty."""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import branch_park
from claude_code_hooks_daemon.core.branch_park import EmptyTop, empty_top_run
from tests.unit.core.test_branch_delete_decision import World, git


@pytest.fixture
def world(tmp_path: Path) -> World:
    """A fresh world."""
    return World(tmp_path)


@pytest.fixture
def walks(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every tip the range walk is asked about."""
    seen: list[str] = []
    real = branch_park._walk_shape

    def spy(repo: Path, target: str, tip: str, timeout: float) -> object:
        seen.append(tip)
        return real(repo, target, tip, timeout)

    monkeypatch.setattr(branch_park, "_walk_shape", spy)
    return seen


def test_a_content_tip_is_judged_without_walking(world: World, walks: list[str]) -> None:
    world.branch("work", "main", "a.txt", "b.txt")
    tip = git(world.work, "rev-parse", "work")
    assert empty_top_run(world.work, tip, "origin/main") == EmptyTop(effective_tip=tip, dropped=())
    assert walks == []


def test_a_merge_tip_is_judged_without_walking(world: World, walks: list[str]) -> None:
    world.branch("work", "main", "a.txt")
    git(world.work, "checkout", "-b", "side", "main")
    world.commit("s.txt")
    git(world.work, "merge", "--no-ff", "-m", "merge", "work")
    tip = git(world.work, "rev-parse", "HEAD")
    assert empty_top_run(world.work, tip, "origin/main") == EmptyTop(effective_tip=tip, dropped=())
    assert walks == []


def test_an_empty_tip_still_walks_and_drops_the_run(world: World, walks: list[str]) -> None:
    world.branch("work", "main", "a.txt")
    real = git(world.work, "rev-parse", "work")
    git(world.work, "checkout", "work")
    git(world.work, "commit", "--allow-empty", "-m", "one")
    first = git(world.work, "rev-parse", "HEAD")
    git(world.work, "commit", "--allow-empty", "-m", "two")
    second = git(world.work, "rev-parse", "HEAD")
    result = empty_top_run(world.work, second, "origin/main")
    assert result == EmptyTop(effective_tip=real, dropped=(second, first))
    assert walks == [second]


def test_a_root_tip_is_judged_without_walking(world: World, walks: list[str]) -> None:
    git(world.work, "checkout", "--orphan", "fresh")
    git(world.work, "commit", "--allow-empty", "-m", "root")
    tip = git(world.work, "rev-parse", "HEAD")
    result = empty_top_run(world.work, tip, "origin/main")
    assert result == EmptyTop(effective_tip=tip, dropped=())
    assert walks == []
