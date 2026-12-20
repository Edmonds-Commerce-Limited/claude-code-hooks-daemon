"""One verdict from four tools (Plan 00666 Task 1.1, issues #802 #812 #224).

Every case is built once on a bare origin plus work clone and judged by:

* the delete decision (:func:`decide_deletions`),
* worktree-reap (:func:`collect_worktree_states` plus :func:`reap_problems`),
* the branch-reject commit list (:func:`compute_inventory`, :func:`file_removal`),
* preflight (:func:`read_pools`, the pool of the ref).

The three outcomes: MERGED (ancestry of the live default or a declared holder, after the
empty-tree run at the top is dropped), HELD elsewhere (every remaining commit
patch-equivalent on a named surviving ref) and REMAINING (listed). A checked-out branch is
proven only by the default or a declared line (owner ruling Q33), so a held-elsewhere branch
checked out is kept, and says so.

Where a tool cannot express an outcome the weakest consistent statement is asserted:

* Preflight is offline: it knows merged (ancestry) and not merged, never "held elsewhere".
  A held-elsewhere branch is therefore asserted NOT merged.
* The reject route ignores the worktree on purpose (the agent's isolation worktree is removed
  before any delete), so a held-elsewhere branch is "nothing remaining" there even checked out.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_removal_request as removal
from claude_code_hooks_daemon.core.branch_creation import read_pools
from claude_code_hooks_daemon.core.branch_delete_decision import DeleteDecision
from claude_code_hooks_daemon.core.branch_inventory import Pool
from claude_code_hooks_daemon.core.branch_park import _write_park_commit
from claude_code_hooks_daemon.core.branch_reject import compute_inventory
from claude_code_hooks_daemon.core.worktree_reaping import (
    WorktreeState,
    collect_worktree_states,
    landed_proof_fn,
    reap_problems,
)
from claude_code_hooks_daemon.core.worktree_verdict import KeepReason
from tests.unit.core.test_branch_delete_decision import World, git
from tests.unit.core.test_branch_delete_decision_superseded import _hold

_CONFIG = BranchesConfig(default="main", integration_lines=["stable/*"])
_TARGETS = ("origin/main", "main")
_OLD_SECONDS = 100_000.0


class Outcome(Enum):
    """The three outcomes, plus a held-elsewhere branch a rule keeps."""

    MERGED = "merged"
    HELD = "held elsewhere"
    HELD_KEPT = "held elsewhere, kept (Q33)"
    REMAINING = "remaining"


@dataclass(frozen=True)
class Case:
    """One scenario: its branch name, how it is built and what every tool must say."""

    name: str
    build: str
    free: Outcome
    checked_out: Outcome
    #: The raw inventory measures against the default only (DESIGN.md section 2), so work a
    #: declared line or a patch-equivalent holder holds is listed there; it is never FILED.
    inventory_empty: bool = True


CASES = (
    Case("empty-commit", "empty_commit", Outcome.MERGED, Outcome.MERGED),
    Case("park-marker", "park_marker", Outcome.MERGED, Outcome.MERGED),
    Case("park-on-line", "park_on_line", Outcome.MERGED, Outcome.MERGED, inventory_empty=False),
    Case("cherry-picked", "cherry_picked", Outcome.HELD, Outcome.HELD_KEPT, inventory_empty=False),
    Case("merge-commit", "merge_commit", Outcome.MERGED, Outcome.MERGED),
    Case("unique", "unique", Outcome.REMAINING, Outcome.REMAINING),
)


@pytest.fixture
def world(tmp_path: Path) -> World:
    """A fresh world whose work clone has a committer identity (park commits need one)."""
    made = World(tmp_path)
    git(made.work, "config", "user.name", "t")
    git(made.work, "config", "user.email", "t@example.invalid")
    return made


def _merged(world: World, name: str) -> None:
    world.branch(name, "main", f"{name}.txt")
    world.merge_to_main(name)


def _empty_commit(world: World, name: str) -> None:
    _merged(world, name)
    git(world.work, "checkout", name)
    git(world.work, "commit", "--allow-empty", "-m", "nothing")
    git(world.work, "push", "origin", name)
    git(world.work, "checkout", "main")


def _park_marker(world: World, name: str) -> None:
    _merged(world, name)
    marker = _write_park_commit(
        world.work, git(world.work, "rev-parse", name), "waiting on review", clear=False
    )
    git(world.work, "update-ref", f"refs/heads/{name}", marker)
    git(world.work, "push", "origin", name)


def _park_on_line(world: World, name: str) -> None:
    world.branch("stable/1", "main", "s.txt")
    world.branch(name, "stable/1", f"{name}.txt")
    git(world.work, "checkout", "stable/1")
    git(world.work, "merge", "--ff-only", name)
    git(world.work, "push", "origin", "stable/1")
    git(world.work, "checkout", "main")
    marker = _write_park_commit(
        world.work, git(world.work, "rev-parse", name), "waiting on review", clear=False
    )
    git(world.work, "update-ref", f"refs/heads/{name}", marker)
    git(world.work, "push", "origin", name)


def _cherry_picked(world: World, name: str) -> None:
    world.branch(name, "main", f"{name}.txt")
    _hold(world, "other", name)


def _merge_commit(world: World, name: str) -> None:
    world.branch(name, "main", f"{name}.txt")
    world.commit("moved-on.txt")
    git(world.work, "push", "origin", "main")
    git(world.work, "checkout", name)
    git(world.work, "merge", "--no-ff", "-m", "sync", "main")
    git(world.work, "push", "origin", name)
    git(world.work, "checkout", "main")
    world.merge_to_main(name)


def _unique(world: World, name: str) -> None:
    world.branch(name, "main", f"{name}.txt")


_BUILDERS = {
    "empty_commit": _empty_commit,
    "park_marker": _park_marker,
    "park_on_line": _park_on_line,
    "cherry_picked": _cherry_picked,
    "merge_commit": _merge_commit,
    "unique": _unique,
}


def _decision(world: World, name: str) -> DeleteDecision:
    return world.decide([name], config=_CONFIG)[name]


def _decision_outcome(world: World, name: str) -> Outcome:
    verdict = _decision(world, name)
    if verdict.allowed:
        return Outcome.HELD if verdict.proof == "superseded" else Outcome.MERGED
    return Outcome.HELD_KEPT if verdict.held_by else Outcome.REMAINING


def _add_worktree(world: World, name: str) -> None:
    where = world.work / "untracked" / "worktrees" / name
    git(world.work, "worktree", "add", str(where), name)
    git(world.work, "fetch", "origin", "--prune")


def _reap_outcome(world: World, name: str) -> Outcome:
    states = collect_worktree_states(
        world.work,
        "origin/main",
        landed_fn=landed_proof_fn(world.work, _TARGETS, config=_CONFIG),
        age_fn=lambda _path: _OLD_SECONDS,
    )
    state: WorktreeState = next(s for s in states if s.branch == name)
    texts = [p.text for p in reap_problems(state) if p.reason is KeepReason.UNMERGED]
    if not texts:
        return Outcome.MERGED
    assert len(texts) == 1, texts
    return Outcome.HELD_KEPT if "held elsewhere" in texts[0] else Outcome.REMAINING


def _reject_files(world: World, name: str) -> bool:
    """Whether the removal route files a vote request for the branch."""
    try:
        removal.file_removal(world.work, _CONFIG, name)
    except removal.RemovalNotFiled:
        return False
    return True


def _preflight_pool(world: World, name: str) -> Pool:
    groups = read_pools(world.work, _CONFIG).groups
    (pool,) = [p for p, works in groups.items() if any(w.name == name for w in works)]
    return pool


def _assert_reject_and_preflight(
    world: World, case: Case, outcome: Outcome, *, checked_out: bool = False
) -> None:
    name = case.name
    commits = compute_inventory(world.work, name, "refs/remotes/origin/main").commits
    pool = _preflight_pool(world, name)
    if outcome is Outcome.REMAINING:
        assert len(commits) == 1
        # GitHub #817: a non-agent branch whose own live remote copy is at exactly its tip
        # is proven (remote-held) for a local delete, so the vote route files nothing for it.
        # Checked out in a worktree, the own copy proves nothing and the vote stays open.
        assert _reject_files(world, name) is checked_out
        assert pool is not Pool.MERGED
        return
    if outcome is Outcome.HELD_KEPT:
        # Checked out, Q33 lets no holder prove it, so the vote route stays open: the one
        # way to remove it. The reject route cannot say more than "kept" here.
        assert _reject_files(world, name)
        assert pool is not Pool.MERGED
        return
    assert (commits == ()) is case.inventory_empty
    assert not _reject_files(world, name)
    if outcome is Outcome.MERGED:
        assert pool is Pool.MERGED
    else:
        # Offline, preflight cannot see a patch-equivalent holder: never "merged".
        assert pool is not Pool.MERGED


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
def test_every_tool_agrees_when_the_branch_is_not_checked_out(world: World, case: Case) -> None:
    _BUILDERS[case.build](world, case.name)
    git(world.work, "fetch", "origin", "--prune")
    assert _decision_outcome(world, case.name) is case.free
    _assert_reject_and_preflight(world, case, case.free)


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
def test_every_tool_agrees_when_the_branch_is_checked_out_in_a_clean_worktree(
    world: World, case: Case
) -> None:
    _BUILDERS[case.build](world, case.name)
    _add_worktree(world, case.name)
    assert _reap_outcome(world, case.name) is case.checked_out
    assert _decision_outcome(world, case.name) is case.checked_out
    _assert_reject_and_preflight(world, case, case.checked_out, checked_out=True)


def test_a_cherry_picked_branch_checked_out_names_q33_and_the_route(world: World) -> None:
    _cherry_picked(world, "feat")
    _add_worktree(world, "feat")
    verdict = _decision(world, "feat")
    assert not verdict.allowed
    assert verdict.held_by == ("origin/other",)
    assert verdict.refusal is not None
    assert "Q33" in verdict.refusal
    assert "delete-branch" in verdict.refusal
