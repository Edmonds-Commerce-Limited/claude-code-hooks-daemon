"""``scratch-sweep-apply`` acts on a linked worktree's scratch as the dry run judges it (GitHub #874).

The dry run judged every registered worktree's scratch root, while the apply judged and
deleted only the main checkout's, so an entry the dry run proved DISPOSABLE in a worktree
was reported and never removed. A real project with a real ``git worktree add``; the apply
holds every worktree entry to the same proofs and the same in-use, keep and TTL checks.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.scratch_apply import ScratchApplyResult, apply_expired_scratch
from tests.support.scratch_tree import GitProject, build_git_project, git

_DAY = 86400.0
_SESSION = "s-20200101T000000Z-aaaaaaaa"


@pytest.fixture
def gp(tmp_path: Path) -> GitProject:
    gp = build_git_project(tmp_path)
    (gp.project / ".claude" / "hooks-daemon").mkdir(parents=True)
    return gp


@pytest.fixture
def worktree(gp: GitProject) -> Path:
    path = gp.tree.base / "wt-one"
    git(gp.project, "worktree", "add", "-q", "-b", "topic", str(path))
    return path


def _scratch_file(worktree: Path, rel: str, content: bytes, age_days: float, now: float) -> Path:
    """A file under the worktree's scratch root, every inode aged ``age_days`` before ``now``."""
    path = worktree / "untracked" / "scratch" / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    stamp = now - age_days * _DAY
    top = worktree / "untracked" / "scratch" / rel.split("/", 1)[0]
    for each in [*top.rglob("*"), top]:
        os.utime(each, (stamp, stamp), follow_symlinks=False)
    return path


def _apply(
    gp: GitProject,
    now: float,
    *,
    cwds: dict[int, Path] | None = None,
    own_session: str | None = "",
    include_worktrees: bool = True,
) -> ScratchApplyResult:
    # The default is the behaviour under test; only a caller that leaves worktrees out says so.
    extra: dict[str, bool] = {} if include_worktrees else {"include_worktrees": False}
    return apply_expired_scratch(
        gp.project,
        own_session=own_session,
        wall_clock=lambda: now,
        process_cwds=lambda: cwds or {1: Path("/elsewhere")},
        **extra,
    )


def test_a_disposable_entry_in_a_linked_worktrees_scratch_is_removed(
    gp: GitProject, worktree: Path
) -> None:
    now = time.time() + 3 * _DAY
    entry = _scratch_file(worktree, "old/sub/a.log", b"alpha", 5, now)
    result = _apply(gp, now)
    assert result.refusal == ""
    assert result.deleted == 1
    assert any("old" in name for name in result.removed)
    assert not entry.exists()
    assert not (worktree / "untracked" / "scratch" / "old").exists()


def test_the_removal_is_recorded_in_the_main_checkouts_event_file(
    gp: GitProject, worktree: Path
) -> None:
    now = time.time() + 3 * _DAY
    _scratch_file(worktree, "old/a.log", b"alpha", 5, now)
    _apply(gp, now)
    events = gp.project / "untracked" / "scratch-disposal-events.jsonl"
    event = json.loads(events.read_text().splitlines()[-1])
    assert event["path"] == str(worktree / "untracked" / "scratch" / "old")


def test_an_entry_inside_its_ttl_in_a_worktree_is_left(gp: GitProject, worktree: Path) -> None:
    now = time.time()
    entry = _scratch_file(worktree, "fresh/a.log", b"alpha", 0, now)
    result = _apply(gp, now)
    assert result.deleted == 0
    assert entry.exists()


def test_a_kept_entry_in_a_worktree_is_left(gp: GitProject, worktree: Path) -> None:
    now = time.time() + 3 * _DAY
    _scratch_file(worktree, "pinned/a.log", b"alpha", 5, now)
    _scratch_file(worktree, "pinned/.scratch-keep", b"keep", 5, now)
    result = _apply(gp, now)
    assert result.deleted == 0
    assert (worktree / "untracked" / "scratch" / "pinned" / "a.log").exists()


def test_an_entry_in_use_in_a_worktree_is_left(gp: GitProject, worktree: Path) -> None:
    now = time.time() + 3 * _DAY
    _scratch_file(worktree, "busy/a.log", b"alpha", 5, now)
    busy = worktree / "untracked" / "scratch" / "busy"
    result = _apply(gp, now, cwds={1: busy})
    assert result.deleted == 0
    assert busy.exists()


def test_an_unproven_entry_in_a_worktree_is_kept_and_named_in_skipped(
    gp: GitProject, worktree: Path
) -> None:
    now = time.time() + 3 * _DAY
    _scratch_file(worktree, "work/draft.py", b"def unfinished():\n    return 42\n", 5, now)
    result = _apply(gp, now)
    assert result.deleted == 0
    assert any("work" in name for name, _why in result.skipped)
    assert (worktree / "untracked" / "scratch" / "work" / "draft.py").exists()


def test_the_calling_sessions_own_directory_in_a_worktree_is_left(
    gp: GitProject, worktree: Path
) -> None:
    now = time.time() + 3 * _DAY
    _scratch_file(worktree, f"{_SESSION}/a.log", b"alpha", 5, now)
    result = _apply(gp, now, own_session="aaaaaaaa")
    assert result.deleted == 0
    assert (worktree / "untracked" / "scratch" / _SESSION / "a.log").exists()


def test_worktrees_can_be_left_out(gp: GitProject, worktree: Path) -> None:
    now = time.time() + 3 * _DAY
    entry = _scratch_file(worktree, "old/a.log", b"alpha", 5, now)
    result = _apply(gp, now, include_worktrees=False)
    assert result.deleted == 0
    assert entry.exists()


def test_the_main_checkouts_entries_are_still_removed_with_a_worktree_present(
    gp: GitProject, worktree: Path
) -> None:
    now = time.time() + 3 * _DAY
    gp.tree.file("main-old/a.log", b"alpha")
    gp.tree.set_tree_mtime("main-old", now - 5 * _DAY)
    _scratch_file(worktree, "wt-old/a.log", b"alpha", 5, now)
    result = _apply(gp, now)
    assert result.deleted == 2
    assert not (gp.tree.root / "main-old").exists()
    assert not (worktree / "untracked" / "scratch" / "wt-old").exists()


def test_a_worktree_with_no_scratch_directory_is_skipped_and_nothing_is_created(
    gp: GitProject, worktree: Path
) -> None:
    result = _apply(gp, time.time())
    assert result.refusal == ""
    assert not (worktree / "untracked").exists()


def test_a_linked_worktree_sweeping_itself_does_not_reach_its_siblings(
    gp: GitProject, worktree: Path
) -> None:
    now = time.time() + 3 * _DAY
    sibling = gp.tree.base / "wt-two"
    git(gp.project, "worktree", "add", "-q", "-b", "topic-two", str(sibling))
    entry = _scratch_file(sibling, "old/a.log", b"alpha", 5, now)
    (worktree / ".claude" / "hooks-daemon").mkdir(parents=True)
    (worktree / "untracked" / "scratch").mkdir(parents=True)
    result = apply_expired_scratch(
        worktree,
        own_session="",
        wall_clock=lambda: now,
        process_cwds=lambda: {1: Path("/elsewhere")},
    )
    assert result.refusal == ""
    assert entry.exists()
