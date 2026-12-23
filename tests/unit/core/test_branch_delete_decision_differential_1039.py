"""A warm run (with saved holder checks) deletes exactly what a cold run does (Plan 00671).

The invariant: a saved record may save time or cause a refusal, never allow a delete by
itself. Each scenario primes the records, changes the world one way, then decides twice:
once with the records in place and once with the file removed. The delete sets must be
identical, so a warm run never deletes more (or less) than a cold one.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_delete_decision import (
    Scope,
    decide_deletions,
    live_heads,
)
from tests.unit.core.test_branch_delete_decision import World, git
from tests.unit.core.test_branch_delete_decision_resumable_1039 import (
    RECORDS,
    _holders,
    _work,
)


@pytest.fixture
def world(tmp_path: Path) -> World:
    """A fresh world: eight holders touching ``shared.txt``, and ``wip-a`` held by none."""
    made = World(tmp_path)
    _holders(made)
    _work(made, "wip-a", "alpha")
    return made


def _decide(
    world: World, names: list[str], scope: Scope = Scope.LOCAL, *, fetch: bool = True
) -> frozenset[str]:
    """The names a decision allows to be deleted, optionally without refreshing the refs."""
    if fetch:
        git(world.work, "fetch", "origin", "--prune")
    config = BranchesConfig()
    decisions = decide_deletions(
        world.work,
        config,
        "main",
        names,
        scope=scope,
        live_tips=live_heads(world.work, config.remote),
        refusals=(),
    )
    return frozenset(name for name, decision in decisions.items() if decision.allowed)


def _warm_equals_cold(
    world: World, names: list[str], scope: Scope = Scope.LOCAL, *, fetch: bool = True
) -> frozenset[str]:
    """Decide with the records, then without them; the sets must match. Returns the set."""
    warm = _decide(world, names, scope, fetch=fetch)
    (world.work / RECORDS).unlink(missing_ok=True)
    cold = _decide(world, names, scope, fetch=fetch)
    assert warm == cold, f"warm {sorted(warm)} differs from cold {sorted(cold)}"
    assert warm <= cold
    return warm


def _holder_takes_the_work(world: World, holder: str) -> None:
    """``holder`` is rebuilt from main with ``wip-a``'s commit cherry-picked onto it."""
    git(world.work, "checkout", "-B", holder, "main")
    git(world.work, "cherry-pick", "-x", "refs/heads/wip-a")
    git(world.work, "push", "--force", "origin", holder)
    git(world.work, "checkout", "main")


def test_a_holder_joining_the_batch_stops_proving_in_both_runs(world: World) -> None:
    _holder_takes_the_work(world, "holder-3")
    assert _decide(world, ["wip-a"]) == {"wip-a"}
    assert _warm_equals_cold(world, ["wip-a", "holder-3"]) == frozenset()


def test_a_default_rewind_does_not_let_a_stale_record_skip_a_holder(world: World) -> None:
    """Main held the first commit when the records were made; the rewind unholds it."""
    git(world.work, "checkout", "wip-a")
    (world.work / "second.txt").write_text("second\n")
    git(world.work, "add", "second.txt")
    git(world.work, "commit", "-m", "second change")
    git(world.work, "push", "origin", "wip-a")
    first, second = git(world.work, "rev-parse", "wip-a~1", "wip-a").split()
    git(world.work, "checkout", "-B", "holder-1", "main")
    git(world.work, "cherry-pick", "-x", first)
    git(world.work, "push", "--force", "origin", "holder-1")
    git(world.work, "checkout", "-B", "holder-2", "main")
    git(world.work, "cherry-pick", "-x", second)
    git(world.work, "push", "--force", "origin", "holder-2")
    git(world.work, "checkout", "main")
    base = git(world.work, "rev-parse", "main")
    git(world.work, "push", "--force", "origin", f"{first}:main")
    _decide(world, ["wip-a"])
    git(world.work, "push", "--force", "origin", f"{base}:main")
    assert _warm_equals_cold(world, ["wip-a"]) == {"wip-a"}


def test_a_holder_deleted_on_the_server_only_proves_nothing_in_either_run(world: World) -> None:
    _holder_takes_the_work(world, "holder-3")
    assert _decide(world, ["wip-a"]) == {"wip-a"}
    git(world.work, "push", "origin", "--delete", "holder-3")
    # No fetch: the tracking ref still shows the holder, only the live listing is without it.
    assert _warm_equals_cold(world, ["wip-a"], fetch=False) == frozenset()


def test_a_holder_whose_server_tip_moved_proves_nothing_in_either_run(world: World) -> None:
    """The seventh scenario (Plan 00671 slice escalation): a reused snapshot cannot admit it."""
    _holder_takes_the_work(world, "holder-3")
    assert _decide(world, ["wip-a"]) == {"wip-a"}
    # Moved on the server only, off the patch (a push would move the tracking ref too).
    main = git(world.origin, "rev-parse", "refs/heads/main")
    git(world.origin, "update-ref", "refs/heads/holder-3", main)
    assert _warm_equals_cold(world, ["wip-a"], fetch=False) == frozenset()


@pytest.mark.parametrize("first", [Scope.LOCAL, Scope.REMOTE])
def test_a_scope_switch_gives_the_same_set_as_a_cold_run(world: World, first: Scope) -> None:
    _holder_takes_the_work(world, "holder-3")
    _decide(world, ["wip-a"], first)
    other = Scope.REMOTE if first is Scope.LOCAL else Scope.LOCAL
    _warm_equals_cold(world, ["wip-a"], other)


def _tear(path: Path) -> None:
    path.write_text("{ torn", encoding="utf-8")


def _old_version(path: Path) -> None:
    document = json.loads(path.read_text(encoding="utf-8"))
    document["version"] = 0
    path.write_text(json.dumps(document), encoding="utf-8")


@pytest.mark.parametrize("damage", [_tear, _old_version], ids=["corrupt", "old-version"])
def test_a_damaged_record_file_gives_the_cold_set(
    world: World, damage: Callable[[Path], None]
) -> None:
    _holder_takes_the_work(world, "holder-3")
    assert _decide(world, ["wip-a"]) == {"wip-a"}
    damage(world.work / RECORDS)
    assert _warm_equals_cold(world, ["wip-a"]) == {"wip-a"}
