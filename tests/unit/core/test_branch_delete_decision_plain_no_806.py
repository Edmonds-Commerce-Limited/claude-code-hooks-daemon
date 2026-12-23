"""A plain "not merged" is found before any holder is walked (Plan 00671, #806).

A branch whose unique commit changes a path that no holder's history ever touched cannot
have a patch-equivalent anywhere, so it is refused as not merged at once: the holder walk
(``git cherry`` per holder) never runs, and the answer does not wait on the time budget.
The check is refusal-only: every shape it must not refuse on is a red case here too.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core import branch_delete_decision
from claude_code_hooks_daemon.core.branch_delete_decision import DeleteDecision, Scope
from tests.unit.core.test_branch_delete_decision import World, git

HOLDERS = 12


@pytest.fixture
def world(tmp_path: Path) -> World:
    """A fresh world."""
    return World(tmp_path)


def _holders(world: World, *, shared: bool = False) -> None:
    """Push ``HOLDERS`` holder branches; each edits ``shared.txt`` when ``shared``."""
    for index in range(HOLDERS):
        name = f"holder-{index}"
        git(world.work, "checkout", "-b", name, "main")
        target = "shared.txt" if shared else f"h{index}.txt"
        (world.work / target).write_text(f"holder {index}\n")
        git(world.work, "add", target)
        git(world.work, "commit", "-m", f"holder {index}")
        git(world.work, "push", "-u", "origin", name)
        git(world.work, "checkout", "main")


def _no_walk(monkeypatch: pytest.MonkeyPatch) -> None:
    def walked(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("a holder was walked before the plain not-merged check")

    monkeypatch.setattr(branch_delete_decision, "_cherry", walked)


def _decide(world: World, scope: Scope = Scope.LOCAL) -> DeleteDecision:
    return world.decide(["wip"], scope)["wip"]


@pytest.mark.parametrize("scope", [Scope.LOCAL, Scope.REMOTE])
def test_a_commit_no_holder_ever_touched_is_refused_as_not_merged_without_a_walk(
    world: World, monkeypatch: pytest.MonkeyPatch, scope: Scope
) -> None:
    _holders(world)
    world.branch("wip", "main", "only-here.txt")
    _no_walk(monkeypatch)
    verdict = _decide(world, scope)
    assert not verdict.allowed
    assert verdict.unproven
    refusal = verdict.refusal or ""
    assert "not merged" in refusal
    assert "only-here.txt" in refusal
    assert "which no holder's history touches" in refusal
    assert "time budget" not in refusal


def test_a_renamed_file_is_judged_on_both_sides_of_the_rename(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _holders(world)
    git(world.work, "checkout", "-b", "wip", "main")
    git(world.work, "mv", "base.txt", "moved.txt")
    git(world.work, "commit", "-m", "rename")
    git(world.work, "push", "-u", "origin", "wip")
    git(world.work, "checkout", "main")
    _no_walk(monkeypatch)
    verdict = _decide(world)
    assert not verdict.allowed
    assert "moved.txt" in (verdict.refusal or "")


def test_a_path_a_holder_touched_is_walked_not_refused_early(world: World) -> None:
    """The commit is cherry-picked onto a holder: the walk finds it, the plain check must not."""
    _holders(world, shared=True)
    git(world.work, "checkout", "-b", "wip", "main")
    (world.work / "shared.txt").write_text("holder 3\n")
    git(world.work, "add", "shared.txt")
    git(world.work, "commit", "-m", "the same change, picked onto a holder")
    git(world.work, "push", "-u", "origin", "wip")
    git(world.work, "checkout", "main")
    verdict = _decide(world)
    assert verdict.allowed, verdict.refusal
    assert verdict.proof == "superseded"


def test_an_empty_commit_is_never_a_plain_no(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """A commit that changes no path gives the check nothing to judge: the walk runs."""
    _holders(world, shared=True)
    git(world.work, "checkout", "-b", "wip", "main")
    for text in ("first", "second"):
        (world.work / "shared.txt").write_text(f"{text}\n")
        git(world.work, "add", "shared.txt")
        git(world.work, "commit", "-m", text)
        if text == "first":
            git(world.work, "commit", "--allow-empty", "-m", "nothing")
    git(world.work, "push", "-u", "origin", "wip")
    git(world.work, "checkout", "main")
    walked: list[str] = []
    real = branch_delete_decision._cherry

    def counting(*args: Any, **kwargs: Any) -> Any:
        walked.append(str(args[1]))
        return real(*args, **kwargs)

    monkeypatch.setattr(branch_delete_decision, "_cherry", counting)
    verdict = _decide(world)
    assert not verdict.allowed
    assert "which no holder's history touches" not in (verdict.refusal or "")
    assert walked, "the holder walk should have run for an empty commit"


def test_the_plain_no_is_also_the_wording_when_the_batch_holds_the_path(world: World) -> None:
    """A path touched only by another name of the run is not a plain no (the run may hold it)."""
    world.branch("wip", "main", "same.txt")
    world.branch("twin", "main", "same.txt")
    verdicts = world.decide(["wip", "twin"])
    for name in ("wip", "twin"):
        assert not verdicts[name].allowed
        assert "which no holder's history touches" not in (verdicts[name].refusal or "")
