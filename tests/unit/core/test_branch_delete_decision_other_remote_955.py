"""A refusal says which remote was asked when the repository has another one (GitHub #955).

The branch tools judge one remote, ``branches.remote``. A branch that a line on a second
remote holds is refused, and the refusal read as if its work were nowhere else. Wording
only: the verdict stays a refusal.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.branch_delete_decision import Scope
from tests.unit.core.test_branch_delete_decision import World, git
from tests.unit.core.test_branch_delete_decision_stale_line_1014 import _decide

_ASKED = "only the remote origin was asked"


@pytest.fixture
def world(tmp_path: Path) -> World:
    made = World(tmp_path)
    made.branch("ci/up", "main", "a.txt")
    return made


def _second_remote(world: World, *refspecs: str) -> None:
    second = world.root / "second.git"
    git(world.root, "init", "--bare", str(second))
    git(world.work, "remote", "add", "priv", str(second))
    git(world.work, "push", "priv", *refspecs)
    git(world.work, "fetch", "priv")


@pytest.mark.parametrize("scope", [Scope.LOCAL, Scope.REMOTE])
def test_a_line_on_the_other_remote_is_named(world: World, scope: Scope) -> None:
    _second_remote(world, "ci/up:refs/heads/line")

    verdict = _decide(world, ["ci/up"], scope)["ci/up"]

    assert not verdict.allowed
    assert _ASKED in (verdict.refusal or "")
    assert "priv/line on another remote" in (verdict.refusal or "")


@pytest.mark.parametrize("refspec", ["main:refs/heads/main", "ci/up:refs/heads/ci/up"])
def test_no_other_holder_leaves_only_the_remote_named(world: World, refspec: str) -> None:
    _second_remote(world, refspec)

    refusal = _decide(world, ["ci/up"], Scope.LOCAL)["ci/up"].refusal or ""

    assert _ASKED in refusal
    assert "another remote was" not in refusal


def test_a_repository_with_one_remote_is_told_nothing_new(world: World) -> None:
    refusal = _decide(world, ["ci/up"], Scope.LOCAL)["ci/up"].refusal or ""

    assert "neither merged into the default" in refusal
    assert _ASKED not in refusal
