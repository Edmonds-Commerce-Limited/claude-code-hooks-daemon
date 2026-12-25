"""A repository that commits straight to its default branch is told in advance (GitHub #993).

The push guard refuses such a push. The first sign was the refusal itself, although the
history says beforehand that the repository does not land its work by merge commit.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.core.test_branch_delete_decision import World, git

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import ProjectContext
from claude_code_hooks_daemon.handlers.session_start.forge_settings_advisor import (
    ForgeSettingsAdvisorHandler,
)

_NEW = {"hook_event_name": "SessionStart", "source": "startup"}
_GUARD = "handlers:\n  pre_tool_use:\n    ancestry_preserving_merge:\n"


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def _direct(world: World, count: int, folder: str = "") -> None:
    for number in range(count):
        world.commit(f"{folder}direct-{number}.txt")
    git(world.work, "push", "origin", "main")


def _merges(world: World, count: int) -> None:
    for number in range(count):
        world.branch(f"topic-{number}", "main", f"topic-{number}.txt")
        git(world.work, "checkout", "main")
        git(world.work, "merge", "--no-ff", "-m", f"merge {number}", f"topic-{number}")
    git(world.work, "push", "origin", "main")


def _said(
    world: World,
    monkeypatch: pytest.MonkeyPatch,
    *,
    branches: BranchesConfig | None = None,
    guard: str | None = None,
) -> str:
    if guard is not None:
        config = world.work / ".claude" / "hooks-daemon.yaml"
        config.parent.mkdir(exist_ok=True)
        config.write_text(guard, encoding="utf-8")
    monkeypatch.setattr(ProjectContext, "is_initialized", classmethod(lambda _cls: True))
    monkeypatch.setattr(ProjectContext, "project_root", classmethod(lambda _cls: world.work))
    handler = ForgeSettingsAdvisorHandler()
    handler.cache_path = world.root / "forge.json"
    handler.run_gh = lambda _args: (127, "", "gh: command not found")
    if branches is not None:
        handler._branches = branches
    return "\n".join(handler.handle(_NEW).context)


def test_a_direct_commit_history_is_named(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    _direct(world, 8)

    said = _said(world, monkeypatch)

    assert "branches.mode: single-branch" in said
    assert "R-GIT-PUSH-NON-MERGE-DEFAULT" in said
    assert "owner" in said


def test_a_merge_history_says_nothing(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    _merges(world, 8)

    assert _said(world, monkeypatch) == ""


def test_more_merges_than_direct_commits_says_nothing(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _direct(world, 5)
    _merges(world, 6)

    assert _said(world, monkeypatch) == ""


def test_a_young_history_says_nothing(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    _direct(world, 2)

    assert _said(world, monkeypatch) == ""


def test_plan_commits_do_not_count(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    (world.work / "CLAUDE" / "Plan").mkdir(parents=True)
    _direct(world, 8, folder="CLAUDE/Plan/")

    assert _said(world, monkeypatch) == ""


def test_single_branch_mode_says_nothing(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    _direct(world, 8)
    branches = BranchesConfig.model_validate({"mode": "single-branch"})

    assert _said(world, monkeypatch, branches=branches) == ""


@pytest.mark.parametrize(
    "setting",
    ["      enabled: false\n", "      options:\n        allow_direct_commits: true\n"],
)
def test_a_guard_that_lets_the_push_through_says_nothing(
    world: World, monkeypatch: pytest.MonkeyPatch, setting: str
) -> None:
    _direct(world, 8)

    assert _said(world, monkeypatch, guard=_GUARD + setting) == ""


def test_the_guard_named_with_its_defaults_is_still_a_refusal(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _direct(world, 8)

    assert "single-branch" in _said(world, monkeypatch, guard=_GUARD + "      enabled: true\n")
