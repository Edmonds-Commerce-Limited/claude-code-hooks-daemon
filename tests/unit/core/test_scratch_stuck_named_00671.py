"""An entry the daemon pass caps as STUCK is named, with the CLI route (Plan 00671 Task 2.7).

The capped entry is never removed, so a count of removals says nothing about it: the
apply result and the one hygiene line must name it, and the CLI report already does.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_handover import HandoverRemoval
from claude_code_hooks_daemon.core.branch_hygiene_runner import HygieneRunner
from claude_code_hooks_daemon.core.scratch_apply import (
    SCRATCH_AUTO_APPLY_ENTRY_SHARE,
    SCRATCH_AUTO_APPLY_MAX_INODES,
    SCRATCH_AUTO_APPLY_SECONDS,
    ScratchApplyResult,
    apply_expired_scratch,
)
from claude_code_hooks_daemon.core.scratch_sweep import render_table
from claude_code_hooks_daemon.core.scratch_ttl_runner import TtlRunResult
from tests.support.scratch_tree import ScratchTree, build_git_project

_DAY = 86400.0
_OVER_CAP = SCRATCH_AUTO_APPLY_SECONDS * SCRATCH_AUTO_APPLY_ENTRY_SHARE + 0.75
_ROUTE = "bin/hooks-daemon scratch-sweep"


@pytest.fixture
def tree(tmp_path: Path) -> ScratchTree:
    tree = build_git_project(tmp_path).tree
    (tmp_path / "project" / ".claude" / "hooks-daemon").mkdir(parents=True)
    return tree


class _Clock:
    """A budget clock that jumps when the walk lists the named entry."""

    def __init__(self, jumps: dict[str, float]) -> None:
        self.jumps = jumps
        self.now = 0.0

    def clock(self) -> float:
        return self.now

    def scandir(self, path: str) -> Any:
        self.now += self.jumps.get(Path(path).name, 0.0)
        return os.scandir(path)


def _capped_apply(tree: ScratchTree) -> ScratchApplyResult:
    now = time.time() + 3 * _DAY
    for name in ("big", "small"):
        tree.file(f"{name}/sub/a.log", b"alpha")
        tree.set_tree_mtime(name, now - 5 * _DAY)
    clock = _Clock({"big": _OVER_CAP})
    return apply_expired_scratch(
        tree.base / "project",
        own_session="",
        budget_seconds=SCRATCH_AUTO_APPLY_SECONDS,
        max_inodes=SCRATCH_AUTO_APPLY_MAX_INODES,
        entry_share=SCRATCH_AUTO_APPLY_ENTRY_SHARE,
        scandir=clock.scandir,
        budget_clock=clock.clock,
        wall_clock=lambda: now,
        process_cwds=lambda: {1: Path("/elsewhere")},
        include_worktrees=False,
    )


class TestTheApplyResultNamesTheCappedEntry:
    def test_the_capped_entry_is_named_with_the_cli_route(self, tree: ScratchTree) -> None:
        result = _capped_apply(tree)
        names = [name for name, _why in result.stuck]
        assert "big" in names
        assert all(_ROUTE in why for name, why in result.stuck if name == "big")

    def test_it_is_never_removed(self, tree: ScratchTree) -> None:
        result = _capped_apply(tree)
        assert "big" not in result.removed
        assert (tree.root / "big").exists()


class TestTheHygieneLineNamesIt:
    """Plan 00665 TTL: the runner has no STUCK verdict; an entry it could not remove is still named."""

    def test_the_one_line_names_an_entry_the_sweep_could_not_remove(self, tmp_path: Path) -> None:
        failed = TtlRunResult(failed=(tmp_path / "untracked" / "scratch" / "ttl-24h" / "big",))
        runner = HygieneRunner(
            sweep=lambda _r, _c: HandoverRemoval(),
            scratch=lambda _r, _s: failed,
            start=lambda job: job(),
            clock=lambda: 0.0,
        )
        runner.kick(tmp_path, BranchesConfig())
        line = runner.take_report(tmp_path)
        assert line is not None
        assert "big" in line
        assert "could not be removed" in line
        assert "\n" not in line


class TestTheCliReportNamesIt:
    def test_the_table_row_carries_the_name_and_the_route(self, tree: ScratchTree) -> None:
        from claude_code_hooks_daemon.core.scratch_apply import ScratchSources, project_config
        from claude_code_hooks_daemon.core.untracked_roots import resolve_sweep_root

        now = time.time() + 3 * _DAY
        for name in ("big", "small"):
            tree.file(f"{name}/sub/a.log", b"alpha")
            tree.set_tree_mtime(name, now - 5 * _DAY)
        clock = _Clock({"big": _OVER_CAP})
        repo = tree.base / "project"
        config = project_config(repo)
        sources = ScratchSources(
            repo=repo,
            config=config,
            budget_seconds=SCRATCH_AUTO_APPLY_SECONDS,
            max_inodes=SCRATCH_AUTO_APPLY_MAX_INODES,
            scandir=clock.scandir,
            wall_clock=lambda: now,
            budget_clock=clock.clock,
            process_cwds=lambda: {1: Path("/elsewhere")},
            git_runner=None,
            entry_share=SCRATCH_AUTO_APPLY_ENTRY_SHARE,
        )
        sweep_root = resolve_sweep_root(
            repo / "untracked" / "scratch",
            project_root=repo,
            config=config.scratch,
            reference_roots=tuple(config.reference_repos.roots),
        )
        text = "\n".join(render_table(sources.classify(sweep_root), max_listed=50))
        big_line = next(line for line in text.splitlines() if line.startswith("big"))
        assert "STUCK" in big_line
        assert _ROUTE in big_line
