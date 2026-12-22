"""A branch whose only unique commits are merges rebuilt from parents on the default (#806).

The shape that timed the superseded proof out: a ``ci/<topic>`` merge whose first parent is
an older default tip and whose second parent is already on the default, replaced on the
default by a later merge of the same topic. Its only commit the default lacks is the merge
itself. When that merge's tree is exactly what a clean re-merge of its parents gives, the
merge adds nothing a person wrote: the default holds every line of it, and the proof needs
no search at all.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_delete_decision
from claude_code_hooks_daemon.core.branch_delete_decision import (
    Scope,
    decide_deletions,
    live_heads,
)
from tests.unit.core.test_branch_delete_decision import World, git


@pytest.fixture
def world(tmp_path: Path) -> World:
    """A fresh world."""
    return World(tmp_path)


def _ci_merge(world: World, *, extra: str | None = None, unlanded: bool = False) -> None:
    """Push ``ci/topic``: an older main merged with ``topic``; main lands ``topic`` later.

    ``extra`` folds one more file into the merge commit itself (an evil merge).
    ``unlanded`` keeps ``topic`` off main, so a parent of the merge is not on the default.
    """
    world.branch("topic", "main", "t.txt")
    git(world.work, "checkout", "-b", "ci/topic", "main")
    git(world.work, "merge", "--no-ff", "-m", "ci merge of topic", "topic")
    if extra is not None:
        (world.work / extra).write_text(extra)
        git(world.work, "add", extra)
        git(world.work, "commit", "--amend", "--no-edit")
    git(world.work, "push", "-u", "origin", "ci/topic")
    git(world.work, "checkout", "main")
    world.commit("later.txt")
    if not unlanded:
        git(world.work, "merge", "--no-ff", "-m", "land topic", "topic")
    git(world.work, "push", "origin", "main")


@pytest.mark.parametrize("scope", [Scope.LOCAL, Scope.REMOTE])
def test_a_merge_rebuilt_exactly_from_parents_on_main_is_held_by_main(
    world: World, scope: Scope
) -> None:
    _ci_merge(world)
    verdict = world.decide(["ci/topic"], scope)["ci/topic"]
    assert verdict.allowed, verdict.refusal
    assert verdict.proof == "superseded"
    assert verdict.holder == "main"
    assert verdict.holders == ("origin/main",)
    assert "rebuilt" in verdict.proof_detail()


def test_the_rebuilt_merge_proof_needs_no_patch_search(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ci_merge(world)

    def no_search(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("the rebuilt-merge proof ran the patch-equivalence search")

    monkeypatch.setattr(branch_delete_decision, "_cherry", no_search)
    verdict = world.decide(["ci/topic"], Scope.REMOTE)["ci/topic"]
    assert verdict.allowed, verdict.refusal


@pytest.mark.parametrize("scope", [Scope.LOCAL, Scope.REMOTE])
def test_a_merge_carrying_its_own_change_is_not_held(world: World, scope: Scope) -> None:
    _ci_merge(world, extra="hand-made.txt")
    verdict = world.decide(["ci/topic"], scope)["ci/topic"]
    assert not verdict.allowed
    assert verdict.unproven


@pytest.mark.parametrize("scope", [Scope.LOCAL, Scope.REMOTE])
def test_a_merge_of_a_parent_main_lacks_is_not_held(world: World, scope: Scope) -> None:
    _ci_merge(world, unlanded=True)
    verdict = world.decide(["ci/topic"], scope)["ci/topic"]
    assert not verdict.allowed
    assert verdict.unproven


@pytest.mark.parametrize("scope", [Scope.LOCAL, Scope.REMOTE])
def test_a_rebuilt_merge_is_not_held_by_a_stale_default(world: World, scope: Scope) -> None:
    """The live default moved since the last fetch: the tracking copy proves nothing."""
    _ci_merge(world)
    git(world.work, "fetch", "origin", "--prune")
    git(world.root, "clone", str(world.origin), str(world.other))
    world.commit("moved.txt", cwd=world.other)
    git(world.other, "push", "origin", "main")
    config = BranchesConfig()
    verdict = decide_deletions(
        world.work,
        config,
        "main",
        ["ci/topic"],
        scope=scope,
        live_tips=live_heads(world.work, config.remote),
        live_check=lambda _branch, _tree: None,
        refusals=(),
    )["ci/topic"]
    assert not verdict.allowed
    assert verdict.unproven


def test_a_criss_cross_merge_rebuilt_from_parents_on_main_is_held(world: World) -> None:
    """Two merge bases: git merge and merge-tree build the same virtual base."""
    world.branch("one", "main", "one.txt")
    world.branch("two", "main", "two.txt")
    git(world.work, "checkout", "-b", "x1", "one")
    git(world.work, "merge", "--no-ff", "-m", "x1", "two")
    git(world.work, "checkout", "-b", "x2", "two")
    git(world.work, "merge", "--no-ff", "-m", "x2", "one")
    git(world.work, "checkout", "-b", "ci/topic", "x1")
    git(world.work, "merge", "--no-ff", "-m", "criss-cross ci merge", "x2")
    git(world.work, "push", "-u", "origin", "ci/topic")
    git(world.work, "checkout", "main")
    git(world.work, "merge", "--no-ff", "-m", "land x1", "x1")
    git(world.work, "merge", "--no-ff", "-m", "land x2", "x2")
    git(world.work, "push", "origin", "main")
    merge_bases = git(world.work, "merge-base", "--all", "x1", "x2").split()
    assert len(merge_bases) == 2
    verdict = world.decide(["ci/topic"], Scope.REMOTE)["ci/topic"]
    assert verdict.allowed, verdict.refusal
    assert verdict.rebuilt_merges


def _chained_ci_merge(
    world: World,
    *,
    lower_extra: str | None = None,
    upper_extra: str | None = None,
    unlanded: bool = False,
) -> None:
    """Push ``ci/topic``: main merged with ``one``, that merge merged with ``two`` (#1038).

    The lower merge is a parent of the upper one and is not on main, so the upper
    merge is rebuilt only through it. ``*_extra`` folds a file into that level's merge
    commit (an evil merge); ``unlanded`` keeps ``two`` off main.
    """
    world.branch("one", "main", "one.txt")
    world.branch("two", "main", "two.txt")
    git(world.work, "checkout", "-b", "ci/topic", "main")
    for topic, extra in (("one", lower_extra), ("two", upper_extra)):
        git(world.work, "merge", "--no-ff", "-m", f"ci merge of {topic}", topic)
        if extra is not None:
            (world.work / extra).write_text(extra)
            git(world.work, "add", extra)
            git(world.work, "commit", "--amend", "--no-edit")
    git(world.work, "push", "-u", "origin", "ci/topic")
    git(world.work, "checkout", "main")
    world.commit("later.txt")
    git(world.work, "merge", "--no-ff", "-m", "land one", "one")
    if not unlanded:
        git(world.work, "merge", "--no-ff", "-m", "land two", "two")
    git(world.work, "push", "origin", "main")


@pytest.mark.parametrize("scope", [Scope.LOCAL, Scope.REMOTE])
def test_a_chain_of_rebuilt_merges_is_held_level_by_level(world: World, scope: Scope) -> None:
    _chained_ci_merge(world)
    verdict = world.decide(["ci/topic"], scope)["ci/topic"]
    assert verdict.allowed, verdict.refusal
    assert verdict.proof == "superseded"
    assert verdict.holders == ("origin/main",)
    assert len(verdict.rebuilt_merges) == 2


def test_a_chain_of_rebuilt_merges_needs_no_patch_search(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _chained_ci_merge(world)

    def no_search(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("the chained rebuilt-merge proof ran the patch-equivalence search")

    monkeypatch.setattr(branch_delete_decision, "_cherry", no_search)
    verdict = world.decide(["ci/topic"], Scope.REMOTE)["ci/topic"]
    assert verdict.allowed, verdict.refusal


@pytest.mark.parametrize("level", ["lower", "upper"])
def test_a_chain_with_a_change_of_its_own_at_any_level_is_not_held(
    world: World, level: str
) -> None:
    if level == "lower":
        _chained_ci_merge(world, lower_extra="hand-made.txt")
    else:
        _chained_ci_merge(world, upper_extra="hand-made.txt")
    verdict = world.decide(["ci/topic"], Scope.REMOTE)["ci/topic"]
    assert not verdict.allowed
    assert verdict.unproven


def test_a_chain_merging_a_topic_main_lacks_is_not_held(world: World) -> None:
    _chained_ci_merge(world, unlanded=True)
    verdict = world.decide(["ci/topic"], Scope.REMOTE)["ci/topic"]
    assert not verdict.allowed
    assert verdict.unproven


def _diamond_ci_merge(world: World, *, arm_extra: str | None = None) -> None:
    """Push ``ci/topic``: the merge of two rebuilt merges, ``main+one`` and ``main+two``.

    Neither arm is on main, so the top merge waits for both. ``arm_extra`` folds a file
    into the second arm's merge commit (an evil merge in one arm only).
    """
    world.branch("one", "main", "one.txt")
    world.branch("two", "main", "two.txt")
    for arm, topic in (("arm-one", "one"), ("arm-two", "two")):
        git(world.work, "checkout", "-b", arm, "main")
        git(world.work, "merge", "--no-ff", "-m", f"ci merge of {topic}", topic)
    if arm_extra is not None:
        (world.work / arm_extra).write_text(arm_extra)
        git(world.work, "add", arm_extra)
        git(world.work, "commit", "--amend", "--no-edit")
    git(world.work, "checkout", "-b", "ci/topic", "arm-one")
    git(world.work, "merge", "--no-ff", "-m", "ci merge of both arms", "arm-two")
    git(world.work, "push", "-u", "origin", "ci/topic")
    git(world.work, "checkout", "main")
    world.commit("later.txt")
    git(world.work, "merge", "--no-ff", "-m", "land one", "one")
    git(world.work, "merge", "--no-ff", "-m", "land two", "two")
    git(world.work, "push", "origin", "main")


def test_a_diamond_of_rebuilt_merges_is_held_once_both_arms_are(world: World) -> None:
    _diamond_ci_merge(world)
    verdict = world.decide(["ci/topic"], Scope.REMOTE)["ci/topic"]
    assert verdict.allowed, verdict.refusal
    assert len(verdict.rebuilt_merges) == 3


def test_a_diamond_with_a_change_of_its_own_in_one_arm_is_not_held(world: World) -> None:
    """Proving the top on one arm alone would let the other arm's own change through."""
    _diamond_ci_merge(world, arm_extra="hand-made.txt")
    verdict = world.decide(["ci/topic"], Scope.REMOTE)["ci/topic"]
    assert not verdict.allowed
    assert verdict.unproven


def test_a_plain_commit_beside_the_merge_is_not_held(world: World) -> None:
    _ci_merge(world)
    git(world.work, "checkout", "ci/topic")
    world.commit("own-work.txt")
    git(world.work, "push", "origin", "ci/topic")
    git(world.work, "checkout", "main")
    verdict = world.decide(["ci/topic"], Scope.REMOTE)["ci/topic"]
    assert not verdict.allowed
    assert verdict.unproven
