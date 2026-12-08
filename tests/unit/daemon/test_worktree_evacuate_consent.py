"""`worktree-reap --reap` gives machine consent only to a started, merged branch (Plan 00646).

"No commit ahead of base" also describes a worktree made at base that never
started, so consent needs the sweep's own judgement (``branch_reflog.judge_branch``):
a branch with a commit of its own, merged. An empty process read is liveness
unknown. Real repositories, as in ``test_worktree_evacuate``.
"""

from __future__ import annotations

import argparse
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import pytest
from tests.support.scratch_tree import ScratchTree, git
from tests.unit.daemon.test_worktree_evacuate import (
    _all_due,
    _build,
    _git_identity,
    _keep_text,
    _main,
    _store,
)

from claude_code_hooks_daemon.core.branch_cleanup import WorktreeBlockersFn, worktree_blockers
from claude_code_hooks_daemon.daemon.cli import cmd_worktree_reap
from claude_code_hooks_daemon.daemon.worktree_evacuate import EvacuateSeams

__all__ = ["_git_identity"]

_UNSTARTED = "agent-unstarted"
_STARTED = "agent-evac-1"


@pytest.fixture
def tree(tmp_path: Path) -> ScratchTree:
    return _build(tmp_path)


def _path(tree: ScratchTree, name: str) -> Path:
    return _main(tree) / ".claude" / "worktrees" / name


def _scratch_of(tree: ScratchTree, name: str) -> Path:
    scratch = _path(tree, name) / "untracked" / "scratch"
    scratch.mkdir(parents=True, exist_ok=True)
    (scratch / "notes.txt").write_text("investigation\n", encoding="utf-8")
    return scratch


def _run(
    tree: ScratchTree,
    name: str,
    *,
    cwds: Callable[[], Mapping[int, Path]] = lambda: {1: Path("/elsewhere")},
    blockers_fn: WorktreeBlockersFn | None = None,
) -> int:
    args = argparse.Namespace(
        project_root=str(_main(tree)),
        base_branch="main",
        reap=True,
        only=[name],
        reap_branches=False,
    )
    now = time.time() + 2 * 86400
    return cmd_worktree_reap(
        args,
        age_fn=lambda _p: 999_999.0,
        process_cwds_fn=cwds,
        blockers_fn=blockers_fn,
        evacuate_seams=EvacuateSeams(wall_clock=lambda: now, process_cwds=cwds),
    )


class TestStartedAndMerged:
    def test_an_unstarted_scratch_only_worktree_is_kept_and_nothing_is_stored(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str]
    ) -> None:
        git(_main(tree), "worktree", "add", "-q", "-b", _UNSTARTED, str(_path(tree, _UNSTARTED)))
        scratch = _scratch_of(tree, _UNSTARTED)

        rc = _run(tree, _UNSTARTED)

        out = capsys.readouterr().out
        assert rc == 1, out
        assert "unstarted: never committed" in _keep_text(out), out
        assert (scratch / "notes.txt").is_file()
        assert not _store(tree).exists()

    def test_a_detached_worktree_is_kept_and_nothing_is_stored(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str]
    ) -> None:
        name = "agent-detached"
        git(_main(tree), "worktree", "add", "-q", "--detach", str(_path(tree, name)), "main")
        scratch = _scratch_of(tree, name)

        rc = _run(tree, name)

        out = capsys.readouterr().out
        assert rc == 1, out
        assert "detached HEAD" in out
        assert (scratch / "notes.txt").is_file()
        assert not _store(tree).exists()

    def test_a_started_merged_worktree_is_still_reaped(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _all_due(tree)

        rc = _run(tree, _STARTED)

        out = capsys.readouterr().out
        assert rc == 0, out
        assert not _path(tree, _STARTED).exists(), out


class TestLiveness:
    def test_an_empty_process_read_refuses_with_liveness_unknown(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _all_due(tree)

        rc = _run(tree, _STARTED, cwds=lambda: {})

        out = capsys.readouterr().out
        assert rc == 1, out
        assert "liveness unknown" in _keep_text(out), out
        assert _path(tree, _STARTED).is_dir()
        assert not _store(tree).exists()

    def test_a_process_appearing_before_packing_keeps_the_worktree_intact(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _all_due(tree)
        worktree = _path(tree, _STARTED)
        started = {"yes": False}

        def blockers(path: Path, regenerable: Sequence[str]) -> tuple[str, ...]:
            found = worktree_blockers(path, regenerable)
            started["yes"] = True
            return tuple(found)

        def cwds() -> Mapping[int, Path]:
            if started["yes"]:
                return {4242: worktree.resolve()}
            return {1: Path("/elsewhere")}

        rc = _run(tree, _STARTED, cwds=cwds, blockers_fn=blockers)

        out = capsys.readouterr().out
        assert rc == 1, out
        assert "pid 4242" in _keep_text(out), out
        assert (worktree / "untracked" / "scratch" / "two.txt").is_file()
        assert not _store(tree).exists()
