"""The superseded proof: every unique commit has a patch-equivalent on a surviving remote ref.

The owner's rule (issue #628): a branch whose work is held on another branch must be
removable. Every commit of the branch that is not on the default branch must be
patch-equivalent, as ``git cherry`` judges it, to a commit on another surviving ref that
is on the remote (a pushed branch or tag) and is not itself removed in the same pass.
"""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_delete_decision
from claude_code_hooks_daemon.core.branch_delete_decision import (
    DeleteDecision,
    Scope,
    decide_deletions,
    live_heads,
)
from claude_code_hooks_daemon.utils.git_repo import run_git
from tests.unit.core.test_branch_delete_decision import World, git


@pytest.fixture
def world(tmp_path: Path) -> World:
    """A fresh world."""
    return World(tmp_path)


def _hold(world: World, holder: str, work: str, *, push: bool = True) -> None:
    """Make ``holder`` (branched from main) carry ``work``'s commits as cherry-picks."""
    git(world.work, "checkout", "-b", holder, "main")
    # A different parent, so the pick is a new commit even within the same second.
    world.commit(f"{holder}-own.txt")
    git(world.work, "cherry-pick", f"main..{work}")
    if push:
        git(world.work, "push", "-u", "origin", holder)
    git(world.work, "checkout", "main")


def test_a_branch_cherry_picked_onto_a_pushed_branch_is_deletable_and_names_it(
    world: World,
) -> None:
    world.branch("feat", "main", "a.txt", "b.txt")
    _hold(world, "other", "feat")
    for scope in (Scope.LOCAL, Scope.REMOTE):
        verdict = world.decide(["feat"], scope)["feat"]
        assert verdict.allowed, verdict.refusal
        assert verdict.proof == "superseded"
        assert verdict.holder == "other"
        assert verdict.holders == ("origin/other",)


def test_a_holder_that_is_only_local_does_not_prove_it(world: World) -> None:
    world.branch("feat", "main", "a.txt")
    _hold(world, "other", "feat", push=False)
    verdict = world.decide(["feat"])["feat"]
    assert not verdict.allowed
    assert verdict.unproven


def test_two_branches_holding_each_others_work_in_one_pass_clear_neither(world: World) -> None:
    world.branch("feat", "main", "a.txt")
    world.branch("other", "main", "b.txt")
    git(world.work, "checkout", "other")
    git(world.work, "cherry-pick", "main..feat")
    git(world.work, "push", "origin", "other")
    git(world.work, "checkout", "feat")
    git(world.work, "cherry-pick", "main..other~1")
    git(world.work, "push", "origin", "feat")
    git(world.work, "checkout", "main")
    both = world.decide(["feat", "other"])
    assert not both["feat"].allowed
    assert not both["other"].allowed
    # Alone, either is held by the survivor.
    assert world.decide(["feat"])["feat"].proof == "superseded"


def _commit_text(world: World, filename: str, text: str) -> None:
    """Commit ``filename`` holding exactly ``text`` on the checked-out branch."""
    (world.work / filename).write_text(text)
    git(world.work, "add", filename)
    git(world.work, "commit", "-m", f"add {filename}")


def _whitespace_variant(world: World, holder_text: str) -> None:
    """``feat`` adds ``a.py`` with a 4-space body; ``other`` adds it as ``holder_text``."""
    git(world.work, "checkout", "-b", "feat", "main")
    _commit_text(world, "a.py", "if x:\n    y\n")
    git(world.work, "push", "-u", "origin", "feat")
    git(world.work, "checkout", "-b", "other", "main")
    _commit_text(world, "a.py", holder_text)
    git(world.work, "push", "-u", "origin", "other")
    git(world.work, "checkout", "main")


@pytest.mark.parametrize("scope", [Scope.LOCAL, Scope.REMOTE])
def test_a_commit_differing_only_in_whitespace_is_not_equivalent(
    world: World, scope: Scope
) -> None:
    _whitespace_variant(world, "if x:\n  y\n")
    verdict = world.decide(["feat"], scope)["feat"]
    assert not verdict.allowed
    assert verdict.unproven


@pytest.mark.parametrize("scope", [Scope.LOCAL, Scope.REMOTE])
def test_a_byte_identical_pick_is_still_equivalent(world: World, scope: Scope) -> None:
    git(world.work, "checkout", "-b", "feat", "main")
    _commit_text(world, "a.py", "if x:\n    y\n")
    git(world.work, "push", "-u", "origin", "feat")
    _hold(world, "other", "feat")
    verdict = world.decide(["feat"], scope)["feat"]
    assert verdict.allowed, verdict.refusal
    assert verdict.proof == "superseded"


def _tag_holds(world: World, *, also_branch: bool) -> None:
    """``feat``'s work is carried by tag ``v1`` and, when asked, by branch ``other``."""
    world.branch("feat", "main", "a.txt")
    git(world.work, "checkout", "-b", "scratch", "main")
    world.commit("scratch-own.txt")
    git(world.work, "cherry-pick", "main..feat")
    git(world.work, "tag", "-a", "-m", "release", "v1")
    git(world.work, "push", "origin", "v1")
    if also_branch:
        git(world.work, "push", "origin", "scratch:other")
    git(world.work, "checkout", "main")
    git(world.work, "branch", "-D", "scratch")


def test_a_remote_proof_never_rests_on_a_tag(world: World) -> None:
    _tag_holds(world, also_branch=False)
    verdict = world.decide(["feat"], Scope.REMOTE)["feat"]
    assert not verdict.allowed
    assert verdict.unproven


def test_a_remote_proof_held_by_a_branch_and_a_tag_anchors_only_the_branch(
    world: World,
) -> None:
    _tag_holds(world, also_branch=True)
    verdict = world.decide(["feat"], Scope.REMOTE)["feat"]
    assert verdict.allowed, verdict.refusal
    assert verdict.holders == ("origin/other",)


@pytest.mark.parametrize("scope", [Scope.LOCAL, Scope.REMOTE])
def test_one_unique_commit_without_an_equivalent_refuses(world: World, scope: Scope) -> None:
    world.branch("feat", "main", "a.txt", "b.txt")
    git(world.work, "checkout", "-b", "other", "main")
    git(world.work, "cherry-pick", "feat~1")
    git(world.work, "push", "-u", "origin", "other")
    git(world.work, "checkout", "main")
    verdict = world.decide(["feat"], scope)["feat"]
    assert not verdict.allowed
    assert verdict.unproven


def test_the_work_split_across_two_surviving_branches_is_covered(world: World) -> None:
    world.branch("feat", "main", "a.txt", "b.txt")
    git(world.work, "checkout", "-b", "one", "main")
    git(world.work, "cherry-pick", "feat~1")
    git(world.work, "push", "-u", "origin", "one")
    git(world.work, "checkout", "-b", "two", "main")
    git(world.work, "cherry-pick", "feat")
    git(world.work, "push", "-u", "origin", "two")
    git(world.work, "checkout", "main")
    verdict = world.decide(["feat"])["feat"]
    assert verdict.allowed, verdict.refusal
    assert set(verdict.holders) == {"origin/one", "origin/two"}


def test_a_branch_cherry_picked_onto_the_default_afterwards_is_deletable(world: World) -> None:
    world.branch("pick", "main", "a.txt", "b.txt")
    git(world.work, "commit", "--allow-empty", "-m", "interleaved")
    git(world.work, "cherry-pick", "pick~1", "pick")
    git(world.work, "push", "origin", "main")
    for scope in (Scope.LOCAL, Scope.REMOTE):
        verdict = world.decide(["pick"], scope)["pick"]
        assert verdict.allowed, verdict.refusal
        assert verdict.proof == "superseded"
        assert verdict.holders == ("origin/main",)


def test_a_stale_tracking_copy_of_the_holder_refuses(world: World) -> None:
    world.branch("feat", "main", "a.txt")
    _hold(world, "other", "feat")
    git(world.work, "fetch", "origin", "--prune")
    git(world.root, "clone", str(world.origin), str(world.other))
    git(world.other, "checkout", "other")
    world.commit("late.txt", cwd=world.other)
    git(world.other, "push", "origin", "other")
    verdict = decide_deletions(
        world.work,
        BranchesConfig(),
        "main",
        ["feat"],
        scope=Scope.LOCAL,
        live_tips=live_heads(world.work, "origin"),
        refusals=(),
    )["feat"]
    assert not verdict.allowed
    assert verdict.unproven


def test_a_tag_on_the_remote_holds_the_work(world: World) -> None:
    world.branch("feat", "main", "a.txt")
    git(world.work, "checkout", "-b", "scratch", "main")
    git(world.work, "cherry-pick", "main..feat")
    git(world.work, "tag", "-a", "-m", "release", "v1")
    git(world.work, "push", "origin", "v1")
    git(world.work, "checkout", "main")
    git(world.work, "branch", "-D", "scratch")
    verdict = world.decide(["feat"])["feat"]
    assert verdict.allowed, verdict.refusal
    assert verdict.proof == "superseded"
    assert verdict.holders == ("tag v1",)
    assert verdict.holder is None


def test_a_tag_that_exists_only_locally_does_not_hold_the_work(world: World) -> None:
    world.branch("feat", "main", "a.txt")
    git(world.work, "checkout", "-b", "scratch", "main")
    git(world.work, "cherry-pick", "main..feat")
    git(world.work, "tag", "v1")
    git(world.work, "checkout", "main")
    git(world.work, "branch", "-D", "scratch")
    assert not world.decide(["feat"])["feat"].allowed


@pytest.mark.parametrize("scope", [Scope.LOCAL, Scope.REMOTE])
def test_a_merge_commit_the_holder_lacks_refuses(world: World, scope: Scope) -> None:
    world.branch("side", "main", "s.txt")
    world.branch("feat", "main", "a.txt")
    git(world.work, "checkout", "feat")
    git(world.work, "merge", "--no-ff", "-m", "merge side", "side")
    git(world.work, "push", "origin", "feat")
    git(world.work, "checkout", "-b", "other", "main")
    git(world.work, "cherry-pick", "main..feat^1", "main..feat^2")
    git(world.work, "push", "-u", "origin", "other")
    git(world.work, "checkout", "main")
    git(world.work, "branch", "-D", "side")
    git(world.work, "push", "origin", "--delete", "side")
    verdict = world.decide(["feat"], scope)["feat"]
    assert not verdict.allowed
    assert verdict.unproven


def test_a_branch_checked_out_in_a_worktree_is_not_proven_by_a_superseding_branch(
    world: World,
) -> None:
    world.branch("feat", "main", "a.txt")
    _hold(world, "other", "feat")
    world.worktree("feat")
    verdict = world.decide(["feat"])["feat"]
    assert not verdict.allowed


def test_the_decision_and_the_log_name_the_holder(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    world.branch("feat", "main", "a.txt")
    _hold(world, "other", "feat")
    with caplog.at_level(logging.INFO):
        verdict = world.decide(["feat"])["feat"]
    assert isinstance(verdict, DeleteDecision)
    assert "origin/other" in verdict.proof_detail()
    assert "patch-equivalent" in verdict.proof_detail()
    assert any(
        "feat" in r.getMessage() and "origin/other" in r.getMessage() for r in caplog.records
    )


def _two_holders_each_holding_one_commit(world: World) -> None:
    """``feat`` has two commits; ``one`` holds the first and ``two`` the second, both padded."""
    world.branch("feat", "main", "a.txt", "b.txt")
    for holder, picked in (("one", "feat~1"), ("two", "feat")):
        git(world.work, "checkout", "-b", holder, "main")
        for padding in range(4):
            world.commit(f"{holder}-pad{padding}.txt")
        git(world.work, "cherry-pick", picked)
        git(world.work, "push", "-u", "origin", holder)
        git(world.work, "checkout", "main")


def test_the_branch_side_is_diffed_once_and_only_equivalent_holder_commits_are(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _two_holders_each_holding_one_commit(world)
    real = run_git
    diffed: list[int] = []

    def counting(cwd: Path, *args: str, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if args[:1] == ("diff-tree",) and "stdin_text" in kwargs:
            diffed.append(len(kwargs["stdin_text"].split()))
        return real(cwd, *args, **kwargs)

    monkeypatch.setattr(branch_delete_decision, "run_git", counting)
    verdict = world.decide(["feat"])["feat"]
    assert verdict.allowed, verdict.refusal
    assert verdict.proof == "superseded"
    # One diff of feat's two commits, then one commit from each holder: never a holder's padding.
    assert sorted(diffed) == [1, 1, 2]


def test_an_exhausted_time_budget_refuses_and_says_so(world: World) -> None:
    world.branch("feat", "main", "a.txt")
    _hold(world, "other", "feat")
    git(world.work, "fetch", "origin", "--prune")
    config = BranchesConfig()
    verdict = decide_deletions(
        world.work,
        config,
        "main",
        ["feat"],
        scope=Scope.LOCAL,
        live_tips=live_heads(world.work, config.remote),
        refusals=(),
        budget=0.0,
    )["feat"]
    assert not verdict.allowed
    assert verdict.unproven
    assert "time budget" in (verdict.refusal or "")


def _first_proof_spends_it_all(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> dict[str, DeleteDecision]:
    """Two superseded candidates; the first proof run uses the whole 50 s budget by itself."""
    world.branch("feat", "main", "a.txt")
    _hold(world, "other", "feat")
    world.branch("more", "main", "b.txt")
    _hold(world, "other2", "more")
    git(world.work, "fetch", "origin", "--prune")
    now = [0.0]

    def slow_search(*_args: Any, **_kwargs: Any) -> None:
        now[0] += 100.0

    monkeypatch.setattr(branch_delete_decision, "_search_holders", slow_search)
    config = BranchesConfig()
    return decide_deletions(
        world.work,
        config,
        "main",
        ["feat", "more"],
        scope=Scope.LOCAL,
        live_tips=live_heads(world.work, config.remote),
        refusals=(),
        budget=50.0,
        clock=lambda: now[0],
    )


def test_a_branch_left_too_little_by_earlier_proofs_is_told_to_run_alone(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GitHub #1039: a retry of the same batch meets the same shared limit, so never advise it."""
    refusal = _first_proof_spends_it_all(world, monkeypatch)["more"].refusal or ""
    assert "this batch of 2 branches" in refusal
    assert "began with 0.0 s left of the 50.0 s" in refusal
    assert "one branch per command" in refusal
    assert "retry" not in refusal


def test_the_branch_that_had_the_whole_budget_keeps_the_lone_wording(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Run alone it would meet the same limit, so the batch advice would be false (#1039 F1)."""
    refusal = _first_proof_spends_it_all(world, monkeypatch)["feat"].refusal or ""
    assert "batch" not in refusal
    assert "retry" in refusal


def test_a_lone_branch_time_out_keeps_the_retry_advice(world: World) -> None:
    """Run alone, the branch had the whole budget, so the batch wording would be wrong."""
    world.branch("feat", "main", "a.txt")
    _hold(world, "other", "feat")
    git(world.work, "fetch", "origin", "--prune")
    config = BranchesConfig()
    refusal = (
        decide_deletions(
            world.work,
            config,
            "main",
            ["feat"],
            scope=Scope.LOCAL,
            live_tips=live_heads(world.work, config.remote),
            refusals=(),
            budget=0.0,
        )["feat"].refusal
        or ""
    )
    assert "batch" not in refusal
    assert "retry" in refusal


def test_a_wording_search_never_costs_a_later_branch_its_superseded_proof(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The held-elsewhere wording of a checked-out branch spends only the time left over."""
    world.branch("aco", "main", "a.txt")
    _hold(world, "holds-aco", "aco")
    world.worktree("aco")
    world.branch("feat", "main", "b.txt")
    _hold(world, "holds-feat", "feat")
    git(world.work, "fetch", "origin", "--prune")
    now = [0.0]

    def slow_wording(*_args: Any, **_kwargs: Any) -> tuple[str, ...]:
        now[0] += 1000.0
        return ()

    monkeypatch.setattr(branch_delete_decision, "_held_labels", slow_wording)
    config = BranchesConfig()
    verdicts = decide_deletions(
        world.work,
        config,
        "main",
        ["aco", "feat"],
        scope=Scope.LOCAL,
        live_tips=live_heads(world.work, config.remote),
        refusals=(),
        budget=100.0,
        clock=lambda: now[0],
    )
    assert verdicts["feat"].allowed, verdicts["feat"].refusal
    assert verdicts["feat"].proof == "superseded"
    assert not verdicts["aco"].allowed
