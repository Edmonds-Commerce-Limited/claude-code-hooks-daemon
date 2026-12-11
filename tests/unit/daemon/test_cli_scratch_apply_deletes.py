"""``housekeeping --run scratch-sweep-apply`` deletes due entries outright (Plan 00657, #632).

No tar, no claim, no archive store. A real git project, the real sweep and one event
line per deleted entry. A .scratch-keep marker, an entry in use and an entry inside its
TTL still win; a REFERENCED entry no longer does.
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from tests.support.scratch_tree import ScratchTree, build_git_project, commit_file, git

from claude_code_hooks_daemon.core.scratch_session import ensure_session_dir
from claude_code_hooks_daemon.daemon.cli import run_scratch_sweep_apply_step
from claude_code_hooks_daemon.utils.git_repo import run_git

_DAY = 86400.0
_SESSION = "s-20261101T000000Z-abcdefgh"


@pytest.fixture
def tree(tmp_path: Path) -> ScratchTree:
    tree = build_git_project(tmp_path).tree
    (tmp_path / "project" / ".claude" / "hooks-daemon").mkdir(parents=True)
    return tree


def _project(tree: ScratchTree) -> Path:
    return tree.base / "project"


def _step(tree: ScratchTree, now: float, cwds: dict[int, Path] | None = None) -> int:
    return run_scratch_sweep_apply_step(
        _project(tree),
        wall_clock=lambda: now,
        process_cwds=lambda: cwds or {1: Path("/elsewhere")},
    )


def _due(tree: ScratchTree, rel: str, now: float, files: int = 1) -> None:
    for index in range(files):
        tree.file(f"{rel}/sub{index % 3}/a{index}.txt", b"alpha")
    tree.set_tree_mtime(rel, now - 5 * _DAY)


def _events(tree: ScratchTree) -> list[dict[str, object]]:
    path = _project(tree) / "untracked" / "scratch-disposal-events.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_a_due_entry_is_deleted_with_no_archive_and_one_event(
    tree: ScratchTree, capsys: pytest.CaptureFixture[str]
) -> None:
    now = time.time() + 3 * _DAY
    _due(tree, "old", now, files=12)
    assert _step(tree, now) == 0
    out = capsys.readouterr().out
    assert not (tree.root / "old").exists()
    assert not (_project(tree) / "untracked" / "scratch-archive").exists()
    events = _events(tree)
    assert [event["path"] for event in events] == [str(tree.root / "old")]
    assert events[0]["files"] == 12
    assert "deleted old" in out
    assert "deleted 1 entries" in out
    assert "alpha" not in out


def test_an_empty_old_session_directory_is_removed_and_a_busy_one_stays(
    tree: ScratchTree, capsys: pytest.CaptureFixture[str]
) -> None:
    born = datetime(2026, 11, 1, tzinfo=UTC)
    empty = ensure_session_dir(tree.root, "aaaaaaaa-session", now=born, checkout="c", branch=None)
    busy = ensure_session_dir(tree.root, "bbbbbbbb-session", now=born, checkout="c", branch=None)
    (busy.path / "work").mkdir()
    (busy.path / "work" / "a.txt").write_text("x")
    now = time.time()
    assert _step(tree, now) == 0
    assert not empty.path.exists()
    assert busy.path.exists()
    assert f"removed empty session directory {empty.path.name}" in capsys.readouterr().out


def test_an_entry_inside_its_ttl_is_left(tree: ScratchTree) -> None:
    now = time.time()
    tree.file("fresh/a.txt", b"x")
    assert _step(tree, now) == 0
    assert (tree.root / "fresh").exists()
    assert _events(tree) == []


def test_a_keep_marker_wins(tree: ScratchTree) -> None:
    now = time.time() + 3 * _DAY
    _due(tree, "kept", now)
    tree.file("kept/.scratch-keep", b"keep")
    tree.set_tree_mtime("kept", now - 5 * _DAY)
    _step(tree, now)
    assert (tree.root / "kept").exists()


def test_an_entry_in_use_wins(tree: ScratchTree) -> None:
    now = time.time() + 3 * _DAY
    _due(tree, "busy", now)
    _step(tree, now, cwds={1: tree.root / "busy"})
    assert (tree.root / "busy").exists()


def test_a_referenced_entry_is_deleted_like_any_other(tree: ScratchTree) -> None:
    now = time.time() + 3 * _DAY
    _due(tree, "cited", now)
    commit_file(_project(tree), "docs/n.md", "see untracked/scratch/cited/sub0/a0.txt\n")
    _step(tree, now)
    assert not (tree.root / "cited").exists()


def test_a_session_directory_child_is_deleted(tree: ScratchTree) -> None:
    now = time.time() + 3 * _DAY
    _due(tree, f"{_SESSION}/entry", now)
    tree.set_tree_mtime(_SESSION, now - 5 * _DAY)
    _step(tree, now)
    assert not (tree.root / _SESSION / "entry").exists()
    assert tree.root.is_dir()


def test_a_deleted_detached_worktree_has_its_record_pruned(
    tree: ScratchTree, capsys: pytest.CaptureFixture[str]
) -> None:
    """A releasable detached worktree goes with its entry, and so does its record (#651)."""
    now = time.time() + 3 * _DAY
    target = tree.root / "holder" / "wt"
    git(_project(tree), "worktree", "add", "-q", "--detach", str(target))
    tree.set_tree_mtime("holder", now - 5 * _DAY)
    assert _step(tree, now) == 0
    out = capsys.readouterr().out
    assert not (tree.root / "holder").exists()
    listing = run_git(_project(tree), "worktree", "list", "--porcelain").stdout
    assert str(target) not in listing
    assert "registrations of the archived worktrees were pruned" in out
