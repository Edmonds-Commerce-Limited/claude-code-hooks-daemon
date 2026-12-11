"""Restoring an archive whose worktree is gone (Plan 00627 Task 6.2, the restore gate).

A session child's archive restores
only into a session directory that already exists there: restore opens the
record's session directory in the destination root and never creates it.

- Evacuation (worktree-reap --reap, branch-sweep --clean) makes that
  directory in the main checkout first, so a session child it archived restores
  after the worktree is gone (Plan 00646 Task 2.7, N691; the test below).
  (A plain scratch sweep no longer archives, so the earlier limit is moot.)
"""

from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

import pytest
from tests.support.scratch_tree import ScratchTree, build_git_project, git

from claude_code_hooks_daemon.daemon.cli import build_parser
from claude_code_hooks_daemon.daemon.worktree_evacuate import EvacuateSeams, sweep_evacuator

_DAY = 86400.0
_SESSION = "s-20261101T000000Z-abcdefgh"


@pytest.fixture
def tree(tmp_path: Path) -> ScratchTree:
    tree = build_git_project(tmp_path).tree
    (tmp_path / "project" / ".claude" / "hooks-daemon").mkdir(parents=True)
    return tree


def _project(tree: ScratchTree) -> Path:
    return tree.base / "project"


def _linked(tree: ScratchTree) -> Path:
    linked = tree.base / "linked"
    git(_project(tree), "worktree", "add", "-q", "-b", "side", str(linked))
    (linked / ".claude" / "hooks-daemon").mkdir(parents=True, exist_ok=True)
    return linked


def _run(project: Path, *argv: str, now: float) -> int:
    args = build_parser().parse_args(["scratch-sweep", *argv])
    args.project_root = project
    return int(
        args.func(
            args,
            wall_clock=lambda: now,
            process_cwds=lambda: {1: Path("/elsewhere")},
        )
    )


def _old(path: Path, content: bytes, now: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    for item in (path, *path.parents):
        os.utime(item, (now - 5 * _DAY, now - 5 * _DAY))
        if item.name == "scratch":
            break


def test_an_evacuated_session_child_restores_once_its_worktree_is_gone(
    tree: ScratchTree, capsys: pytest.CaptureFixture[str]
) -> None:
    now = time.time() + 3 * _DAY
    project = _project(tree)
    linked = project / "untracked" / "worktrees" / "linked"
    git(project, "worktree", "add", "-q", "-b", "side", str(linked))
    (linked / ".claude" / "hooks-daemon").mkdir(parents=True, exist_ok=True)
    _old(linked / "untracked" / "scratch" / _SESSION / "work" / "a.txt", b"alpha", now)

    evacuated, lines = sweep_evacuator(
        project,
        # Both process seams: the classification's and the live-worktree probe's.
        seams=EvacuateSeams(wall_clock=lambda: now, process_cwds=lambda: {1: Path("/elsewhere")}),
        process_cwds=lambda: {1: Path("/elsewhere")},
    )("side", linked, False)
    assert evacuated, lines
    archive_id = (
        next(line for line in lines if line.startswith("ARCHIVED"))
        .split(" archive ")[1]
        .split(";")[0]
    )
    shutil.rmtree(linked)
    git(project, "worktree", "prune")
    capsys.readouterr()

    assert _run(project, "restore", archive_id, now=time.time()) == 0
    assert (tree.root / _SESSION / "work" / "a.txt").read_bytes() == b"alpha"
