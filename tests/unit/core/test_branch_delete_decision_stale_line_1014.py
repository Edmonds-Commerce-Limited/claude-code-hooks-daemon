"""A refusal names a holder that only a stale tracking ref saw (GitHub #1014).

A release line holds a merged branch, but the line moved on the remote after the
last fetch. Its tracking ref no longer equals the live tip, so it rightly proves
nothing. The generic "neither merged into the default nor held by a declared
integration line" would send the operator looking for a missing merge, so the
refusal names the line and says to fetch, as the stale-default refusal does (#731).
Wording only: the verdict stays a refusal.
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
_LINE = "release/1"


def _line_holding(world: World, name: str) -> None:
    """Push ``release/1`` with ``name`` merged into it, ``name`` itself unmerged to main."""
    git(world.work, "checkout", "-b", _LINE, "main")
    git(world.work, "merge", "--no-ff", "-m", f"merge {name}", name)
    git(world.work, "push", "-u", "origin", _LINE)
    git(world.work, "checkout", "main")


def _move_the_line_behind_the_clones_back(world: World) -> None:
    git(world.root, "clone", str(world.origin), str(world.other))
    git(world.other, "checkout", _LINE)
    world.commit("later.txt", cwd=world.other)
    git(world.other, "push", "origin", _LINE)


def _decide(world: World, names: list[str], scope: Scope) -> dict[str, DeleteDecision]:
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
    return World(tmp_path)


def _git_fetch(world: World) -> None:
    git(world.work, "fetch", "origin", "--prune")


@pytest.mark.parametrize("scope", [Scope.REMOTE, Scope.LOCAL])
def test_a_line_that_moved_since_the_fetch_is_named(world: World, scope: Scope) -> None:
    world.branch("fix/a", "main", "a.txt")
    _line_holding(world, "fix/a")
    _move_the_line_behind_the_clones_back(world)

    verdict = _decide(world, ["fix/a"], scope)["fix/a"]

    assert not verdict.allowed
    refusal = verdict.refusal or ""
    assert _NEVER_MERGED not in refusal
    assert f"origin/{_LINE}" in refusal
    assert "has moved since the last fetch" in refusal
    assert "git fetch origin" in refusal


def test_after_a_fetch_the_line_proves_it(world: World) -> None:
    world.branch("fix/a", "main", "a.txt")
    _line_holding(world, "fix/a")
    _move_the_line_behind_the_clones_back(world)
    _git_fetch(world)

    verdict = _decide(world, ["fix/a"], Scope.REMOTE)["fix/a"]

    assert verdict.allowed, verdict.refusal
    assert verdict.holder == _LINE


def test_a_holder_gone_from_the_remote_says_so(world: World) -> None:
    world.branch("fix/a", "main", "a.txt")
    _line_holding(world, "fix/a")
    git(world.root, "clone", str(world.origin), str(world.other))
    git(world.other, "push", "origin", f":refs/heads/{_LINE}")

    verdict = _decide(world, ["fix/a"], Scope.REMOTE)["fix/a"]

    assert not verdict.allowed
    refusal = verdict.refusal or ""
    assert f"origin/{_LINE}" in refusal
    assert "no longer exists on origin" in refusal
    assert "has moved" not in refusal


def test_a_stale_line_that_does_not_hold_it_is_not_named(world: World) -> None:
    world.branch("fix/a", "main", "a.txt")
    world.branch("fix/b", "main", "b.txt")
    _line_holding(world, "fix/b")
    _move_the_line_behind_the_clones_back(world)

    verdict = _decide(world, ["fix/a"], Scope.REMOTE)["fix/a"]

    assert not verdict.allowed
    refusal = verdict.refusal or ""
    assert _NEVER_MERGED in refusal
    assert _LINE not in refusal
