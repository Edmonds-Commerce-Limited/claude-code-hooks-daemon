"""A git-holding entry deferred for an unwalked sibling names the CLI sweep (Plan 00671, Task 2.7).

The daemon pass cannot clear such an entry while a large live session stays unwalked, so the
reason says which command does, and nobody waits on the daemon pass.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.scratch_retire import RetireResult, retire_entries
from tests.support.scratch_tree import GitProject, build_git_project

_SESSION = "s-20200101T000000Z-aaaaaaaa"
_SIBLING = "s-20190101T000000Z-cccccccc"
_CLI = "hooks-daemon scratch-sweep"


@pytest.fixture
def gp(tmp_path: Path) -> GitProject:
    gp = build_git_project(tmp_path)
    (gp.project / ".claude" / "hooks-daemon").mkdir(parents=True)
    return gp


def _inodes(top: Path) -> int:
    return sum(len(dirs) + len(files) for _, dirs, files in os.walk(top)) + 1


def _text(result: RetireResult, entry: str) -> str:
    return next(line.text for line in result.lines if line.entry == entry)


def test_the_deferral_of_a_git_holding_entry_names_the_cli_sweep(gp: GitProject) -> None:
    gp.tree.file(f"{_SESSION}/done.log", b"noise\n")
    gp.tree.file(f"{_SESSION}/store/HEAD", b"ref: refs/heads/main\n")
    cap = _inodes(gp.tree.root / _SESSION) - 1
    gp.tree.git_marker(f"{_SIBLING}/wt", gitdir=str(gp.tree.root / _SESSION / "store"))
    for index in range(cap * 3):
        gp.tree.file(f"{_SIBLING}/bulk/f{index:04}.log", b"noise\n")

    result = retire_entries(
        gp.project,
        gp.tree.root / _SESSION,
        ["store", "done.log"],
        dry_run=True,
        max_inodes=cap,
        process_cwds=lambda: {1: Path("/elsewhere")},
    )

    text = _text(result, "store")
    assert "not walked to the end" in text
    assert _CLI in text
