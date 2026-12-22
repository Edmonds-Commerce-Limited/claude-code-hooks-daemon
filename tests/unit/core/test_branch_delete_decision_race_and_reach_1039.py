"""Two reviewer findings on the resumable proof (Plan 00671).

A. A holder that moves between the start-of-run snapshot and its check: the check must run
   against the commit the record is keyed on, never the moving ref name.
B. ``PlainNotMerged`` is raised out of ``_search_holders`` and caught by the three sites
   that call the search; every route reaches it only through ``decide_deletions``, so a
   lone plain-not-merged branch is refused, without a crash, on every route.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_delete_decision
from claude_code_hooks_daemon.core.branch_cleanup import decide_local_batch
from claude_code_hooks_daemon.core.branch_delete_decision import (
    Scope,
    decide_deletions,
    live_heads,
)
from claude_code_hooks_daemon.core.branch_handover import _decide_local_batch
from claude_code_hooks_daemon.daemon.branch_safety import delete_branches
from tests.unit.core.test_branch_delete_decision import World, git
from tests.unit.core.test_branch_delete_decision_resumable_1039 import (
    RECORDS,
    _holders,
    _work,
)

SRC = Path(branch_delete_decision.__file__).parent.parent
SHA = re.compile(r"^[0-9a-f]{40}$")


@pytest.fixture
def world(tmp_path: Path) -> World:
    """A fresh world with eight holders touching ``shared.txt``."""
    made = World(tmp_path)
    _holders(made)
    return made


def test_a_holder_that_moves_after_the_snapshot_is_checked_at_the_snapshot_tip(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _work(world, "wip-a", "alpha")
    git(world.work, "fetch", "origin", "--prune")
    old = git(world.work, "rev-parse", "refs/remotes/origin/holder-3")
    elsewhere = git(world.work, "rev-parse", "refs/remotes/origin/holder-4")
    real = branch_delete_decision._cherry
    asked: list[str] = []

    def moving(repo: Path, upstream: str, tip: str) -> Any:
        if not asked:
            # After the run's snapshot, before the holder is checked.
            git(world.work, "update-ref", "refs/remotes/origin/holder-3", elsewhere)
        asked.append(upstream)
        return real(repo, upstream, tip)

    monkeypatch.setattr(branch_delete_decision, "_cherry", moving)
    config = BranchesConfig()
    decide_deletions(
        world.work,
        config,
        "main",
        ["wip-a"],
        scope=Scope.LOCAL,
        live_tips=live_heads(world.work, config.remote),
        refusals=(),
    )
    assert asked and all(SHA.match(upstream) for upstream in asked), asked
    assert old in asked
    entries = json.loads((world.work / RECORDS).read_text(encoding="utf-8"))["entries"]
    keys = [key for key in entries if key.endswith(":refs/remotes/origin/holder-3:" + old)]
    assert keys, "the check of holder-3 is not keyed on the commit it was run against"
    assert not [
        key for key in entries if key.endswith(":refs/remotes/origin/holder-3:" + elsewhere)
    ]


def _calls_of(tree: ast.AST, name: str) -> list[str]:
    """The enclosing function of every call to ``name`` in ``tree``."""
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            for inner in ast.walk(node):
                if (
                    isinstance(inner, ast.Call)
                    and isinstance(inner.func, ast.Name)
                    and inner.func.id == name
                ):
                    found.append(node.name)
    return found


def test_only_the_three_catching_sites_call_the_search_and_no_other_module_names_it() -> None:
    source = (SRC / "core" / "branch_delete_decision.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    callers = {c for c in _calls_of(tree, "_superseded") if c != "_superseded"}
    assert callers == {"_decide_one", "_held_labels", "_batch_holder"}
    functions = {
        n.name: ast.get_source_segment(source, n) or ""
        for n in ast.walk(tree)
        if isinstance(n, ast.FunctionDef)
    }
    for caller in callers:
        assert "PlainNotMerged" in functions[caller], f"{caller} does not catch PlainNotMerged"
    uses = re.compile(
        r"\b(_superseded|_search_holders)\(|\bPlainNotMerged\b|import\s+.*_superseded"
    )
    others = [
        path
        for path in SRC.rglob("*.py")
        if path.name != "branch_delete_decision.py" and uses.search(path.read_text("utf-8"))
    ]
    assert others == [], f"routes reach the plain-no raise directly: {others}"


def _lone(world: World) -> None:
    """``wip-a`` changes a path no holder's history touched, and is held nowhere."""
    git(world.work, "checkout", "-b", "wip-a", "main")
    (world.work / "only-here.txt").write_text("x\n")
    git(world.work, "add", "only-here.txt")
    git(world.work, "commit", "-m", "only here")
    git(world.work, "checkout", "main")
    git(world.work, "fetch", "origin", "--prune")


def test_a_lone_plain_not_merged_branch_is_refused_on_every_route(world: World) -> None:
    _lone(world)
    config = BranchesConfig()
    live = live_heads(world.work, config.remote)
    cleanup = decide_local_batch(world.work, config, "main", ["wip-a"], live=live, refusals=())
    assert not cleanup["wip-a"].allowed
    assert "which no holder's history touches" in (cleanup["wip-a"].refusal or "")
    # Handover returns only the verdicts of the branches that passed: none is no deletion.
    handover = _decide_local_batch(world.work, config, "main", ["wip-a"], live, ())
    assert "wip-a" not in handover or not handover["wip-a"].allowed
    report = delete_branches(
        world.work, ["wip-a"], protected_ref="origin/main", dry_run=True, remote="origin"
    )
    assert report.refused
    assert report.deleted == ()
