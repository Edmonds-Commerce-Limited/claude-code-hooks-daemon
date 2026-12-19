"""The reap's commit reasons come from the delete decision, not raw rev-list/cherry counts (Plan 00666).

A branch is checked out in the worktree being judged, so owner ruling Q33 applies: only the
default or a declared integration line proves it. The reason says what the decision found:
held elsewhere (named, with the route) or the remaining commits (listed), as ONE problem.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_delete_decision import Scope, decide_deletions, live_heads
from claude_code_hooks_daemon.core.branch_park import _write_park_commit
from claude_code_hooks_daemon.core.worktree_reaping import (
    CommitVerdict,
    WorktreeState,
    collect_worktree_states,
    landed_proof_fn,
    reap_problems,
)
from claude_code_hooks_daemon.core.worktree_verdict import KeepReason, Problem
from tests.unit.core.test_branch_delete_decision import World, git
from tests.unit.core.test_branch_delete_decision_superseded import _hold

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


def _commit_problems(problems: tuple[Problem, ...]) -> list[Problem]:
    return [p for p in problems if p.reason is KeepReason.UNMERGED]


def test_a_cherry_picked_branch_is_kept_as_held_elsewhere_with_the_q33_route(
    world: World,
) -> None:
    world.branch("feat", "main", "a.txt", "b.txt")
    _hold(world, "other", "feat")
    state = _state(world, "feat")
    problems = _commit_problems(reap_problems(state))
    assert len(problems) == 1, problems
    text = problems[0].text
    assert "held elsewhere on origin/other" in text
    assert "checked out here" in text
    assert "Q33" in text
    assert "delete-branch" in text
    assert "patch(es)" not in text
    assert "not on the base branch" not in text


def test_the_named_route_for_a_held_elsewhere_branch_is_true(world: World) -> None:
    world.branch("feat", "main", "a.txt")
    _hold(world, "other", "feat")
    where = world.work / "untracked" / "worktrees" / "feat"
    git(world.work, "worktree", "add", str(where), "feat")
    git(world.work, "fetch", "origin", "--prune")
    git(world.work, "worktree", "remove", str(where))
    verdict = decide_deletions(
        world.work,
        _CONFIG,
        "main",
        ["feat"],
        scope=Scope.LOCAL,
        live_tips=live_heads(world.work, _CONFIG.remote),
        refusals=(),
    )["feat"]
    assert verdict.allowed, verdict.refusal
    assert verdict.proof == "superseded"


def test_a_branch_with_real_unique_commits_lists_them_as_one_problem(world: World) -> None:
    world.branch("work", "main", "a.txt", "b.txt")
    tips = git(world.work, "rev-list", "--abbrev-commit", "main..work").split()
    state = _state(world, "work")
    problems = _commit_problems(reap_problems(state))
    assert len(problems) == 1, problems
    text = problems[0].text
    assert "2 commit(s) remain" in text
    for short in tips:
        assert short[:7] in text
    assert "add a.txt" in text
    assert "add b.txt" in text
    assert "patch(es)" not in text
    assert "not on the base branch" not in text


def test_the_remaining_list_is_bounded(world: World) -> None:
    world.branch("big", "main", *[f"f{i}.txt" for i in range(8)])
    text = _commit_problems(reap_problems(_state(world, "big")))[0].text
    assert "8 commit(s) remain" in text
    assert "and 3 more" in text


def test_a_dirty_worktree_on_an_empty_topped_merged_branch_is_refused_for_its_paths(
    world: World,
) -> None:
    world.branch("done", "main", "done.txt")
    world.merge_to_main("done")
    tip = git(world.work, "rev-parse", "done")
    marker = _write_park_commit(world.work, tip, "waiting on review", clear=False)
    git(world.work, "update-ref", "refs/heads/done", marker)
    git(world.work, "push", "origin", "done")
    where = world.work / "untracked" / "worktrees" / "done"
    git(world.work, "worktree", "add", str(where), "done")
    (where / "scratch.txt").write_text("unsaved")
    git(world.work, "fetch", "origin", "--prune")
    landed = landed_proof_fn(world.work, _TARGETS, config=_CONFIG)
    state = next(
        s
        for s in collect_worktree_states(
            world.work, "origin/main", landed_fn=landed, age_fn=lambda _path: _OLD_SECONDS
        )
        if s.branch == "done"
    )
    problems = reap_problems(state)
    assert [p.reason for p in problems] == [KeepReason.DIRTY]
    assert "scratch.txt" in problems[0].text


def test_a_dirty_worktree_on_unique_work_reports_both_the_paths_and_the_commits(
    world: World,
) -> None:
    world.branch("work", "main", "a.txt")
    where = world.work / "untracked" / "worktrees" / "work"
    git(world.work, "worktree", "add", str(where), "work")
    (where / "scratch.txt").write_text("unsaved")
    git(world.work, "fetch", "origin", "--prune")
    landed = landed_proof_fn(world.work, _TARGETS, config=_CONFIG)
    state = next(
        s
        for s in collect_worktree_states(
            world.work, "origin/main", landed_fn=landed, age_fn=lambda _path: _OLD_SECONDS
        )
        if s.branch == "work"
    )
    reasons = [p.reason for p in reap_problems(state)]
    assert KeepReason.DIRTY in reasons
    assert len(_commit_problems(reap_problems(state))) == 1


def _state_with_commits_ahead() -> WorktreeState:
    return WorktreeState(
        name="feat",
        path=Path("/tree/feat"),
        branch="feat",
        uncommitted_paths=(),
        commits_ahead_of_base=2,
        unlanded_patches=2,
        live_process_pids=(),
        age_seconds=_OLD_SECONDS,
        tip="a" * 40,
        reflog_unheld="",
    )


def test_a_keep_rule_verdict_clears_the_commit_rules_only_at_the_tip_it_judged() -> None:
    tip = "a" * 40
    at_tip = replace(_state_with_commits_ahead(), commit_verdict=CommitVerdict("", tip=tip))
    assert _commit_problems(reap_problems(at_tip)) == []


def test_a_keep_rule_verdict_for_another_tip_does_not_clear_the_commit_rules() -> None:
    stale = replace(_state_with_commits_ahead(), commit_verdict=CommitVerdict("", tip="b" * 40))
    texts = [p.text for p in _commit_problems(reap_problems(stale))]
    assert any("not on the base branch" in t for t in texts), texts
    assert any("patch(es)" in t for t in texts), texts


def test_a_keep_rule_verdict_with_no_tip_does_not_clear_the_commit_rules() -> None:
    unbound = replace(_state_with_commits_ahead(), commit_verdict=CommitVerdict(""))
    assert _commit_problems(reap_problems(unbound))
