"""A batch whose first branch would use the whole budget is still judged, across re-runs.

Plan 00671 (GitHub #1039): each holder check is recorded against the branch tip, the
holder and its tip, so a re-run skips the holders already checked, and a batch is finished
slice by slice. A record may only save time or cause a refusal: it never allows a delete
by itself, because every holder that could prove a branch is checked live again.
"""

from __future__ import annotations

import json
from collections.abc import Callable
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
from tests.unit.core.test_branch_delete_decision import World, git

HOLDERS = 8
BUDGET = 5.0
RECORDS = Path("untracked/branch-inventory/superseded-proofs.json")


class FakeClock:
    """A clock only the holder walk advances: one second per ``git cherry``."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def world(tmp_path: Path) -> World:
    """A fresh world."""
    return World(tmp_path)


@pytest.fixture
def clock() -> FakeClock:
    """The fake clock."""
    return FakeClock()


@pytest.fixture
def walks(monkeypatch: pytest.MonkeyPatch, clock: FakeClock) -> list[tuple[str, str]]:
    """Every ``git cherry`` made as ``(branch tip, holder ref)``; each costs one second."""
    seen: list[tuple[str, str]] = []
    real = branch_delete_decision._cherry
    real_inexact = branch_delete_decision._inexact

    def counting(repo: Path, upstream: str, tip: str) -> Any:
        seen.append((tip, upstream))
        return real(repo, upstream, tip)

    def charged(*args: Any, **kwargs: Any) -> Any:
        # The last step of a holder check: the second is spent once the check is whole.
        done = real_inexact(*args, **kwargs)
        clock.now += 1.0
        return done

    monkeypatch.setattr(branch_delete_decision, "_cherry", counting)
    monkeypatch.setattr(branch_delete_decision, "_inexact", charged)
    return seen


def _holders(world: World) -> None:
    """``HOLDERS`` holder branches, each with its own edit of ``shared.txt``."""
    for index in range(HOLDERS):
        git(world.work, "checkout", "-b", f"holder-{index}", "main")
        (world.work / "shared.txt").write_text(f"holder {index}\n")
        git(world.work, "add", "shared.txt")
        git(world.work, "commit", "-m", f"holder {index}")
        git(world.work, "push", "-u", "origin", f"holder-{index}")
        git(world.work, "checkout", "main")


def _work(world: World, name: str, text: str) -> None:
    """``name``: one commit editing ``shared.txt`` to ``text`` that no holder carries."""
    git(world.work, "checkout", "-b", name, "main")
    (world.work / "shared.txt").write_text(f"{text}\n")
    git(world.work, "add", "shared.txt")
    git(world.work, "commit", "-m", text)
    git(world.work, "push", "-u", "origin", name)
    git(world.work, "checkout", "main")


def _slice(
    world: World, names: list[str], clock: FakeClock, *, budget: float = BUDGET
) -> dict[str, DeleteDecision]:
    """One ``decide_deletions`` call (one slice) after a fetch, on the fake clock."""
    git(world.work, "fetch", "origin", "--prune")
    config = BranchesConfig()
    return decide_deletions(
        world.work,
        config,
        "main",
        names,
        scope=Scope.LOCAL,
        live_tips=live_heads(world.work, config.remote),
        refusals=(),
        budget=budget,
        clock=clock,
    )


def _unfinished(decisions: dict[str, DeleteDecision]) -> bool:
    return any(
        "time budget" in (d.refusal or "") or "re-run" in (d.refusal or "")
        for d in decisions.values()
    )


def _until_done(
    world: World, names: list[str], clock: FakeClock, *, most: int = 12
) -> tuple[dict[str, DeleteDecision], int]:
    """Slice until no refusal is about time; the last decisions and the slices it took."""
    decisions = _slice(world, names, clock)
    runs = 1
    while _unfinished(decisions) and runs < most:
        decisions = _slice(world, names, clock)
        runs += 1
    return decisions, runs


def test_every_branch_of_a_batch_is_judged_across_reruns_with_no_holder_checked_twice(
    world: World, clock: FakeClock, walks: list[tuple[str, str]]
) -> None:
    _holders(world)
    _work(world, "wip-a", "alpha")
    _work(world, "wip-b", "beta")
    decisions, runs = _until_done(world, ["wip-a", "wip-b"], clock)
    assert not _unfinished(decisions), f"still unfinished after {runs} slices"
    for name in ("wip-a", "wip-b"):
        assert not decisions[name].allowed
        assert decisions[name].unproven
        assert "time budget" not in (decisions[name].refusal or "")
    assert len(walks) == len(set(walks)), "a holder was checked twice for the same tip"


def test_a_changed_tip_loses_its_record_and_an_unchanged_one_keeps_it(
    world: World, clock: FakeClock, walks: list[tuple[str, str]]
) -> None:
    _holders(world)
    _work(world, "wip-a", "alpha")
    _work(world, "wip-b", "beta")
    _until_done(world, ["wip-a", "wip-b"], clock)
    tip_b = git(world.work, "rev-parse", "refs/heads/wip-b")
    git(world.work, "checkout", "wip-a")
    (world.work / "shared.txt").write_text("alpha again\n")
    git(world.work, "add", "shared.txt")
    git(world.work, "commit", "-m", "alpha again")
    git(world.work, "push", "origin", "wip-a")
    git(world.work, "checkout", "main")
    new_tip_a = git(world.work, "rev-parse", "refs/heads/wip-a")
    walks.clear()
    _slice(world, ["wip-a", "wip-b"], clock, budget=1000.0)
    # Only the holder that moved (wip-a, now a holder of the unchanged wip-b) is new to it.
    again = {holder for tip, holder in walks if tip == tip_b}
    moved = git(world.work, "rev-parse", "refs/remotes/origin/wip-a")
    assert again <= {moved}, f"an unchanged tip was walked: {again}"
    assert len([1 for tip, _ref in walks if tip == new_tip_a]) >= HOLDERS


def test_a_forged_record_that_says_a_holder_covers_everything_allows_nothing(
    world: World, clock: FakeClock, walks: list[tuple[str, str]]
) -> None:
    _holders(world)
    _work(world, "wip-a", "alpha")
    _until_done(world, ["wip-a"], clock)
    path = world.work / RECORDS
    document = json.loads(path.read_text(encoding="utf-8"))
    assert document["entries"], "the first runs recorded nothing"
    for entry in document["entries"].values():
        entry["covered"] = entry["considered"]
    path.write_text(json.dumps(document), encoding="utf-8")
    verdict = _slice(world, ["wip-a"], clock, budget=1000.0)["wip-a"]
    assert not verdict.allowed
    assert verdict.unproven


def test_a_holder_that_moves_is_checked_again_and_can_now_prove_the_branch(
    world: World, clock: FakeClock, walks: list[tuple[str, str]]
) -> None:
    _holders(world)
    _work(world, "wip-a", "alpha")
    _until_done(world, ["wip-a"], clock)
    git(world.work, "checkout", "-B", "holder-3", "main")
    git(world.work, "cherry-pick", "refs/heads/wip-a")
    git(world.work, "push", "--force", "origin", "holder-3")
    git(world.work, "checkout", "main")
    verdict = _slice(world, ["wip-a"], clock, budget=1000.0)["wip-a"]
    assert verdict.allowed, verdict.refusal


@pytest.mark.parametrize(
    "damage",
    [
        lambda path: path.write_text("{ not json", encoding="utf-8"),
        lambda path: path.write_text(json.dumps({"version": -1, "entries": {}}), encoding="utf-8"),
        lambda path: path.write_bytes(b"\x00\x01\x02"),
    ],
    ids=["torn", "old-version", "binary"],
)
def test_a_damaged_record_file_reads_as_empty_and_the_verdict_is_the_cold_one(
    world: World,
    clock: FakeClock,
    walks: list[tuple[str, str]],
    damage: Callable[[Path], object],
) -> None:
    _holders(world)
    _work(world, "wip-a", "alpha")
    cold = _slice(world, ["wip-a"], clock, budget=1000.0)["wip-a"]
    path = world.work / RECORDS
    assert path.is_file(), "no record file was written"
    damage(path)
    warm = _slice(world, ["wip-a"], clock, budget=1000.0)["wip-a"]
    assert (warm.allowed, warm.refusal) == (cold.allowed, cold.refusal)
    assert not list(path.parent.glob("*.tmp")), "a temporary file was left behind"


def test_a_scope_switch_never_reads_the_other_scopes_records(
    world: World, clock: FakeClock, walks: list[tuple[str, str]]
) -> None:
    """LOCAL counts commits a holder contains; REMOTE only patch-equivalents."""
    _holders(world)
    _work(world, "wip-a", "alpha")
    _slice(world, ["wip-a"], clock, budget=1000.0)
    local_walks = len(walks)
    git(world.work, "fetch", "origin", "--prune")
    config = BranchesConfig()
    decide_deletions(
        world.work,
        config,
        "main",
        ["wip-a"],
        scope=Scope.REMOTE,
        live_tips=live_heads(world.work, config.remote),
        refusals=(),
        budget=1000.0,
        clock=clock,
    )
    assert len(walks) > local_walks, "the remote proof reused the local proof's records"


def test_a_single_long_proof_names_its_shape_and_is_never_refused_only_for_time(
    world: World, clock: FakeClock, walks: list[tuple[str, str]]
) -> None:
    """One branch alone: the slice that runs out says where it got to, and a re-run ends it."""
    _holders(world)
    _work(world, "wip-a", "alpha")
    first = _slice(world, ["wip-a"], clock)["wip-a"]
    text = first.refusal or ""
    assert "1 unique commit(s)" in text
    assert "9 holder(s)" in text
    assert "a re-run continues from there" in text
    assert "retry, or prove it another way" not in text
    final, runs = _until_done(world, ["wip-a"], clock)
    assert runs <= 4
    assert not final["wip-a"].allowed
    assert "neither merged into the default nor held" in (final["wip-a"].refusal or "")
