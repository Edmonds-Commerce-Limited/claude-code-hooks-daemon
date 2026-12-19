"""Empty-tree commits on top of a branch are dropped before any proof is judged.

An empty-tree commit has exactly one parent and that parent's tree (a park marker is one).
A branch whose only commits beyond the work it holds are such commits loses nothing when
it goes, so the decision judges the newest non-empty ancestor instead. Merges and root
commits are never empty, and an empty commit below real work does not make that work held.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_delete_decision import DeleteDecision, Scope
from claude_code_hooks_daemon.core.branch_park import _write_park_commit
from tests.unit.core.test_branch_delete_decision import World, git
from tests.unit.core.test_branch_delete_decision_superseded import _hold


@pytest.fixture
def world(tmp_path: Path) -> World:
    """A fresh world whose work clone has a committer identity (park commits need one)."""
    made = World(tmp_path)
    git(made.work, "config", "user.name", "t")
    git(made.work, "config", "user.email", "t@example.invalid")
    return made


def _empty_on_top(world: World, name: str, count: int = 1) -> list[str]:
    """``count`` empty commits on ``name``, pushed; the new shas, newest first."""
    git(world.work, "checkout", name)
    made: list[str] = []
    for index in range(count):
        git(world.work, "commit", "--allow-empty", "-m", f"nothing {index}")
        made.append(git(world.work, "rev-parse", "HEAD"))
    git(world.work, "push", "origin", name)
    git(world.work, "checkout", "main")
    return made[::-1]


def _park_on_top(world: World, name: str) -> str:
    """A daemon park marker (the park writer's own commit) on ``name``, pushed."""
    tip = git(world.work, "rev-parse", name)
    marker = _write_park_commit(world.work, tip, "waiting on review", clear=False)
    git(world.work, "update-ref", f"refs/heads/{name}", marker)
    git(world.work, "push", "origin", name)
    return marker


def _merged(world: World, name: str) -> None:
    """``name`` with one commit, merged into main."""
    world.branch(name, "main", f"{name}.txt")
    world.merge_to_main(name)


@pytest.mark.parametrize("scope", [Scope.LOCAL, Scope.REMOTE])
@pytest.mark.parametrize("count", [1, 2])
def test_empty_commits_over_merged_work_are_deletable(
    world: World, scope: Scope, count: int
) -> None:
    _merged(world, "done")
    real_tip = git(world.work, "rev-parse", "done")
    dropped = _empty_on_top(world, "done", count)
    verdict = world.decide(["done"], scope)["done"]
    assert verdict.allowed, verdict.refusal
    assert verdict.proof == "default"
    assert verdict.tip == dropped[0]
    assert verdict.effective_tip == real_tip
    assert verdict.empties_dropped == tuple(dropped)


@pytest.mark.parametrize("scope", [Scope.LOCAL, Scope.REMOTE])
def test_a_park_marker_over_merged_work_is_deletable(world: World, scope: Scope) -> None:
    _merged(world, "done")
    marker = _park_on_top(world, "done")
    verdict = world.decide(["done"], scope)["done"]
    assert verdict.allowed, verdict.refusal
    assert verdict.proof == "default"
    assert verdict.tip == marker
    assert verdict.empties_dropped == (marker,)


@pytest.mark.parametrize("scope", [Scope.LOCAL, Scope.REMOTE])
def test_a_park_marker_over_work_in_an_integration_line_is_held_by_the_line(
    world: World, scope: Scope
) -> None:
    config = BranchesConfig(integration_lines=["stable/*"])
    world.branch("stable/1", "main", "s.txt")
    world.branch("feat", "stable/1", "f.txt")
    git(world.work, "checkout", "stable/1")
    git(world.work, "merge", "--ff-only", "feat")
    git(world.work, "push", "origin", "stable/1")
    git(world.work, "checkout", "main")
    marker = _park_on_top(world, "feat")
    verdict = world.decide(["feat"], scope, config=config)["feat"]
    assert verdict.allowed, verdict.refusal
    assert verdict.proof == "holder"
    assert verdict.holder == "stable/1"
    assert verdict.empties_dropped == (marker,)


def test_a_content_commit_over_merged_work_is_still_refused(world: World) -> None:
    _merged(world, "done")
    git(world.work, "checkout", "done")
    world.commit("extra.txt")
    git(world.work, "push", "origin", "done")
    git(world.work, "checkout", "main")
    verdict = world.decide(["done"])["done"]
    assert not verdict.allowed
    assert verdict.unproven
    assert verdict.empties_dropped == ()


def test_a_content_commit_under_an_empty_one_is_still_refused(world: World) -> None:
    _merged(world, "done")
    git(world.work, "checkout", "done")
    extra = world.commit("extra.txt")
    git(world.work, "push", "origin", "done")
    git(world.work, "checkout", "main")
    dropped = _empty_on_top(world, "done")
    verdict = world.decide(["done"])["done"]
    assert not verdict.allowed
    assert verdict.unproven
    assert verdict.empties_dropped == tuple(dropped)
    assert verdict.effective_tip == extra


def test_an_empty_merge_commit_is_never_discounted(world: World) -> None:
    _merged(world, "done")
    world.branch("side", "main", "side.txt")
    git(world.work, "checkout", "done")
    git(world.work, "merge", "--no-ff", "-s", "ours", "-m", "ours", "side")
    git(world.work, "push", "origin", "done")
    git(world.work, "checkout", "main")
    verdict = world.decide(["done"])["done"]
    assert not verdict.allowed
    assert verdict.unproven
    assert verdict.empties_dropped == ()


def test_an_empty_root_commit_is_never_discounted(world: World) -> None:
    git(world.work, "checkout", "--orphan", "orphan")
    git(world.work, "rm", "-rf", "--quiet", ".")
    git(world.work, "commit", "--allow-empty", "-m", "root")
    git(world.work, "push", "origin", "orphan")
    git(world.work, "checkout", "main")
    verdict = world.decide(["orphan"])["orphan"]
    assert not verdict.allowed
    assert verdict.empties_dropped == ()


def test_empty_commits_over_unmerged_work_stay_refused(world: World) -> None:
    world.branch("wip", "main", "a.txt")
    dropped = _empty_on_top(world, "wip", 2)
    verdict = world.decide(["wip"])["wip"]
    assert not verdict.allowed
    assert verdict.unproven
    assert verdict.empties_dropped == tuple(dropped)


def test_an_empty_commit_in_the_middle_of_unique_work_proves_nothing(world: World) -> None:
    world.branch("wip", "main", "a.txt")
    _empty_on_top(world, "wip")
    git(world.work, "checkout", "wip")
    world.commit("b.txt")
    git(world.work, "push", "origin", "wip")
    git(world.work, "checkout", "main")
    verdict = world.decide(["wip"])["wip"]
    assert not verdict.allowed
    assert verdict.empties_dropped == ()


@pytest.mark.parametrize("scope", [Scope.LOCAL, Scope.REMOTE])
def test_a_cherry_picked_branch_with_an_empty_commit_on_top_is_held_elsewhere(
    world: World, scope: Scope
) -> None:
    world.branch("feat", "main", "a.txt", "b.txt")
    _hold(world, "other", "feat")
    dropped = _empty_on_top(world, "feat")
    verdict = world.decide(["feat"], scope)["feat"]
    assert verdict.allowed, verdict.refusal
    assert verdict.proof == "superseded"
    assert verdict.holder == "other"
    assert verdict.holders == ("origin/other",)
    assert verdict.empties_dropped == tuple(dropped)


def test_a_cherry_picked_branch_without_an_empty_commit_is_unchanged(world: World) -> None:
    world.branch("feat", "main", "a.txt")
    _hold(world, "other", "feat")
    verdict: DeleteDecision = world.decide(["feat"])["feat"]
    assert verdict.allowed
    assert verdict.proof == "superseded"
    assert verdict.empties_dropped == ()
    assert verdict.effective_tip == verdict.tip
