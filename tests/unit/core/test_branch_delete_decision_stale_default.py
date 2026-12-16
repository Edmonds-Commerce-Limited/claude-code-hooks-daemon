"""A refusal says WHY the default proof was skipped: a stale tracking default (#731).

The local remote-tracking copy of the default can be behind the live remote default when
the branch was merged after the last fetch. Such a copy never proves a delete, but the
refusal must name the stale default and the fetch, not claim the branch is unmerged.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_delete_decision import (
    DeleteDecision,
    Scope,
    decide_deletions,
    live_heads,
)
from tests.unit.core.test_branch_delete_decision import World, git

_NEVER_MERGED = "neither merged into the default"


def _merge_behind_the_clones_back(world: World, name: str) -> None:
    """Merge ``name`` into the remote main from a second clone; ``work`` does not fetch."""
    git(world.root, "clone", str(world.origin), str(world.other))
    git(world.other, "merge", "--ff-only", f"origin/{name}")
    git(world.other, "push", "origin", "main")


def _decide(
    world: World, names: list[str], scope: Scope = Scope.LOCAL
) -> dict[str, DeleteDecision]:
    """The decision with NO fetch first, the live heads read from the real remote."""
    config = BranchesConfig()
    return decide_deletions(
        world.work,
        config,
        "main",
        names,
        scope=scope,
        live_tips=live_heads(world.work, config.remote),
        live_check=lambda _branch, _tree: None,
        refusals=(),
    )


@pytest.fixture
def world(tmp_path: Path) -> World:
    """A fresh world."""
    return World(tmp_path)


@pytest.mark.parametrize("scope", [Scope.LOCAL, Scope.REMOTE])
def test_a_merge_after_the_last_fetch_names_the_stale_default(world: World, scope: Scope) -> None:
    world.branch("done", "main", "a.txt")
    _merge_behind_the_clones_back(world, "done")
    verdict = _decide(world, ["done"], scope)["done"]
    assert not verdict.allowed
    assert verdict.unproven
    assert _NEVER_MERGED not in (verdict.refusal or "")
    assert "has moved since the last fetch" in (verdict.refusal or "")
    assert "git fetch origin" in (verdict.refusal or "")


def test_single_and_batch_refusals_agree(world: World) -> None:
    world.branch("done", "main", "a.txt")
    world.branch("also", "main", "b.txt")
    _merge_behind_the_clones_back(world, "done")
    batch = _decide(world, ["done", "also"])
    single = _decide(world, ["done"])
    assert single["done"].refusal == batch["done"].refusal


def test_after_a_fetch_the_default_proof_allows(world: World) -> None:
    world.branch("done", "main", "a.txt")
    _merge_behind_the_clones_back(world, "done")
    git(world.work, "fetch", "origin", "--prune")
    verdict = _decide(world, ["done"])["done"]
    assert verdict.allowed, verdict.refusal
    assert verdict.proof == "default"


def test_a_genuinely_unmerged_branch_keeps_the_never_merged_text(world: World) -> None:
    world.branch("work-in-progress", "main", "w.txt")
    git(world.work, "fetch", "origin", "--prune")
    verdict = _decide(world, ["work-in-progress"])["work-in-progress"]
    assert not verdict.allowed
    assert _NEVER_MERGED in (verdict.refusal or "")
    assert "since the last fetch" not in (verdict.refusal or "")


def test_a_default_missing_from_the_live_heads_has_its_own_text(world: World) -> None:
    world.branch("done", "main", "a.txt")
    verdict = decide_deletions(
        world.work,
        BranchesConfig(),
        "main",
        ["done"],
        scope=Scope.LOCAL,
        live_tips={"done": "0" * 40},
        live_check=lambda _branch, _tree: None,
        refusals=(),
    )["done"]
    assert not verdict.allowed
    assert "origin has no live main" in (verdict.refusal or "")
    assert _NEVER_MERGED not in (verdict.refusal or "")


def test_no_local_copy_of_the_default_says_so(world: World) -> None:
    world.branch("done", "main", "a.txt")
    git(world.work, "update-ref", "-d", "refs/remotes/origin/main")
    verdict = _decide(world, ["done"])["done"]
    assert not verdict.allowed
    assert "no local copy of origin/main" in (verdict.refusal or "")
    assert "git fetch origin" in (verdict.refusal or "")
    assert "has moved" not in (verdict.refusal or "")


def test_the_configured_remote_name_is_in_the_text(world: World) -> None:
    world.branch("done", "main", "a.txt")
    _merge_behind_the_clones_back(world, "done")
    git(world.work, "remote", "rename", "origin", "upstream")
    config = BranchesConfig(remote="upstream")
    verdict = decide_deletions(
        world.work,
        config,
        "main",
        ["done"],
        scope=Scope.LOCAL,
        live_tips=live_heads(world.work, "upstream"),
        live_check=lambda _branch, _tree: None,
        refusals=(),
    )["done"]
    assert "upstream/main has moved since the last fetch" in (verdict.refusal or "")
    assert "git fetch upstream" in (verdict.refusal or "")
