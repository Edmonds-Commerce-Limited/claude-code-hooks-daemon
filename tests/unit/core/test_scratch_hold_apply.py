"""The scratch apply holds an UNCERTAIN linked-worktree entry and the reap proofs then pass (#1060, S1).

A real project and a real ``git worktree add``. The apply never deletes an UNCERTAIN entry; in a
linked worktree whose origin marker names this side it MOVES the entry into the hold store, and
the worktree's scratch then names no keeper. Nothing here reaps: the existing proofs do that.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import ScratchConfig
from claude_code_hooks_daemon.core import scratch_hold
from claude_code_hooks_daemon.core.merged_worktree_disposal import scratch_keeper
from claude_code_hooks_daemon.core.scratch_apply import ScratchApplyResult, apply_expired_scratch
from claude_code_hooks_daemon.core.scratch_hold_store import HeldRecord, HoldLimits, HoldStore
from claude_code_hooks_daemon.core.worktree_side import mark_origin
from tests.support.scratch_tree import GitProject, build_git_project, git

_DAY = 86400.0


@pytest.fixture
def gp(tmp_path: Path) -> GitProject:
    gp = build_git_project(tmp_path)
    (gp.project / ".claude" / "hooks-daemon").mkdir(parents=True)
    return gp


@pytest.fixture
def worktree(gp: GitProject) -> Path:
    path = gp.tree.base / "wt-one"
    git(gp.project, "worktree", "add", "-q", "-b", "topic", str(path))
    mark_origin(path, gp.project)
    return path


@pytest.fixture
def proc(tmp_path: Path) -> Path:
    root = tmp_path / "fake-proc"
    root.mkdir()
    return root


def _note(root: Path, name: str, now: float, body: bytes = b"plain note") -> Path:
    """A plain one-file entry under ``root``'s scratch, aged five days before ``now``."""
    entry = root / "untracked" / "scratch" / name
    entry.parent.mkdir(parents=True, exist_ok=True)
    entry.mkdir(exist_ok=True)
    (entry / "note.txt").write_bytes(body)
    stamp = now - 5 * _DAY
    for each in (entry / "note.txt", entry):
        os.utime(each, (stamp, stamp), follow_symlinks=False)
    return entry


def _apply(gp: GitProject, now: float, proc: Path) -> ScratchApplyResult:
    return apply_expired_scratch(
        gp.project,
        own_session="",
        wall_clock=lambda: now,
        process_cwds=lambda: {1: Path("/elsewhere")},
        hold_proc_root=proc,
    )


def _store(gp: GitProject) -> HoldStore:
    return HoldStore(gp.project / "untracked" / "scratch-held", HoldLimits(500, 10**9))


def _events(gp: GitProject, kind: str) -> list[dict[str, object]]:
    path = gp.project / "untracked" / "scratch-disposal-events.jsonl"
    if not path.exists():
        return []
    lines = [json.loads(line) for line in path.read_text().splitlines() if line]
    return [each for each in lines if each["event"] == kind]


def test_an_uncertain_entry_in_a_marked_linked_worktree_is_held_not_deleted(
    gp: GitProject, worktree: Path, proc: Path
) -> None:
    now = time.time() + 3 * _DAY
    entry = _note(worktree, "note", now)
    result = _apply(gp, now, proc)
    assert not entry.exists()
    assert result.deleted == 0
    assert result.held == ("wt-one:note",)
    assert result.held_bytes == len(b"plain note")
    listing = _store(gp).list()
    assert listing.count == 1
    held = gp.project / "untracked" / "scratch-held" / listing.records[0].hold_id / "content"
    assert (held / "note.txt").read_bytes() == b"plain note"
    assert len(_events(gp, "scratch-hold")) == 1


def test_once_held_the_worktrees_scratch_has_no_keeper(
    gp: GitProject, worktree: Path, proc: Path
) -> None:
    now = time.time() + 3 * _DAY
    _note(worktree, "note", now)
    assert scratch_keeper(worktree, ScratchConfig(), now) is not None
    _apply(gp, now, proc)
    assert scratch_keeper(worktree, ScratchConfig(), now) is None


def test_the_held_entry_restores_where_it_was(gp: GitProject, worktree: Path, proc: Path) -> None:
    now = time.time() + 3 * _DAY
    entry = _note(worktree, "note", now)
    _apply(gp, now, proc)
    store = _store(gp)
    store.restore(store.list().records[0].hold_id)
    assert (entry / "note.txt").read_bytes() == b"plain note"


def test_an_entry_in_the_main_checkouts_own_scratch_is_not_held(
    gp: GitProject, worktree: Path, proc: Path
) -> None:
    now = time.time() + 3 * _DAY
    entry = _note(gp.project, "note", now)
    result = _apply(gp, now, proc)
    assert entry.exists()
    assert result.held == ()
    assert _store(gp).list().count == 0
    assert any("UNCERTAIN" in why for _name, why in result.skipped)


def test_a_referenced_entry_in_a_marked_linked_worktree_is_reported_and_never_moved(
    gp: GitProject, worktree: Path, proc: Path
) -> None:
    """REFERENCED: a tracked file names the entry. Only UNCERTAIN is ever held."""
    now = time.time() + 3 * _DAY
    entry = _note(worktree, "note", now)
    (worktree / "NOTES.md").write_text("The findings are in untracked/scratch/note/note.txt\n")
    git(worktree, "add", "NOTES.md")
    git(worktree, "commit", "-q", "-m", "name the scratch entry")
    result = _apply(gp, now, proc)
    assert (entry / "note.txt").read_bytes() == b"plain note"
    assert result.held == ()
    assert any("REFERENCED" in why for _name, why in result.skipped)
    assert not (gp.project / "untracked" / "scratch-held").exists()


def test_a_worktree_without_an_origin_marker_keeps_its_entry(gp: GitProject, proc: Path) -> None:
    now = time.time() + 3 * _DAY
    path = gp.tree.base / "wt-unmarked"
    git(gp.project, "worktree", "add", "-q", "-b", "other", str(path))
    entry = _note(path, "note", now)
    result = _apply(gp, now, proc)
    assert entry.exists()
    assert result.held == ()
    assert any("origin" in why for _name, why in result.skipped)


def test_a_process_cwd_in_the_worktree_keeps_the_entry(
    gp: GitProject, worktree: Path, proc: Path
) -> None:
    now = time.time() + 3 * _DAY
    entry = _note(worktree, "note", now)
    (proc / "9" / "").mkdir(parents=True)
    (proc / "9" / "cwd").symlink_to(worktree)
    result = _apply(gp, now, proc)
    assert entry.exists()
    assert result.held == ()
    assert any("cwd" in why for _name, why in result.skipped)


def test_at_the_id_limit_the_next_hold_is_refused_as_store_full(
    gp: GitProject, worktree: Path, proc: Path
) -> None:
    now = time.time() + 3 * _DAY
    (gp.project / ".claude" / "hooks-daemon.yaml").write_text("scratch:\n  hold_max_ids: 1\n")
    _note(worktree, "one", now)
    _note(worktree, "two", now)
    result = _apply(gp, now, proc)
    assert len(result.held) == 1
    assert sum(1 for _name, why in result.skipped if "store full" in why) == 1
    refused = _events(gp, "scratch-hold-refused")
    assert len(refused) == 1
    assert "store full" in str(refused[0]["reason"])
    remaining = [p for p in (worktree / "untracked" / "scratch").iterdir() if p.is_dir()]
    assert len(remaining) == 1


def test_the_per_pass_byte_budget_skips_further_holds_and_reports_them(
    gp: GitProject, worktree: Path, proc: Path
) -> None:
    now = time.time() + 3 * _DAY
    (gp.project / ".claude" / "hooks-daemon.yaml").write_text(
        "scratch:\n  hold_pass_max_bytes: 15\n"
    )
    _note(worktree, "one", now)
    _note(worktree, "two", now)
    result = _apply(gp, now, proc)
    assert len(result.held) == 1
    assert result.held_bytes == len(b"plain note")
    assert sum(1 for _name, why in result.skipped if "per-pass byte budget" in why) == 1
    assert result.deleted == 0
    remaining = [p for p in (worktree / "untracked" / "scratch").iterdir() if p.is_dir()]
    assert len(remaining) == 1
    assert (remaining[0] / "note.txt").read_bytes() == b"plain note"
    assert _events(gp, "scratch-hold-refused") == []


def test_a_skipped_hold_is_taken_by_the_next_pass(
    gp: GitProject, worktree: Path, proc: Path
) -> None:
    now = time.time() + 3 * _DAY
    (gp.project / ".claude" / "hooks-daemon.yaml").write_text(
        "scratch:\n  hold_pass_max_bytes: 15\n"
    )
    _note(worktree, "one", now)
    _note(worktree, "two", now)
    _apply(gp, now, proc)
    second = _apply(gp, now, proc)
    assert len(second.held) == 1
    assert _store(gp).list().count == 2


def test_the_budget_is_shared_by_every_root_of_one_pass(
    gp: GitProject, worktree: Path, proc: Path
) -> None:
    now = time.time() + 3 * _DAY
    other = gp.tree.base / "wt-two"
    git(gp.project, "worktree", "add", "-q", "-b", "topic2", str(other))
    mark_origin(other, gp.project)
    (gp.project / ".claude" / "hooks-daemon.yaml").write_text(
        "scratch:\n  hold_pass_max_bytes: 15\n"
    )
    _note(worktree, "one", now)
    _note(other, "two", now)
    result = _apply(gp, now, proc)
    assert len(result.held) == 1
    assert sum(1 for _name, why in result.skipped if "per-pass byte budget" in why) == 1


def test_one_entrys_oserror_does_not_end_the_pass(
    gp: GitProject, worktree: Path, proc: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = time.time() + 3 * _DAY
    one = _note(worktree, "one", now)
    _note(worktree, "two", now)
    real = scratch_hold.hold_linked_entry

    def failing_for_one(store: HoldStore, **kwargs: Any) -> HeldRecord:
        if kwargs["name"] == "one":
            raise OSError("a node went away")
        return real(store, **kwargs)

    monkeypatch.setattr(scratch_hold, "hold_linked_entry", failing_for_one)
    result = _apply(gp, now, proc)
    assert result.held == ("wt-one:two",)
    assert one.exists()
    assert any("a node went away" in why for _name, why in result.skipped)


def test_a_session_child_is_never_held(gp: GitProject, worktree: Path, proc: Path) -> None:
    now = time.time() + 3 * _DAY
    session = "s-20200101T000000Z-aaaaaaaa"
    child = _note(worktree, f"{session}/inner", now)
    result = _apply(gp, now, proc)
    assert child.exists()
    assert result.held == ()


def test_the_status_lines_show_held_ids_bytes_the_oldest_and_the_limits(
    gp: GitProject, worktree: Path, proc: Path
) -> None:
    from claude_code_hooks_daemon.core.scratch_hold_store import hold_status_lines

    now = time.time() + 3 * _DAY
    _note(worktree, "note", now)
    _apply(gp, now, proc)
    text = "\n".join(hold_status_lines(_store(gp).list()))
    assert f"held: 1 ids / {len(b'plain note')} bytes (limits 500 ids / 1000000000 bytes)" in text
    assert "oldest held" in text


def test_the_status_lines_of_an_empty_store_say_nothing_is_held() -> None:
    from claude_code_hooks_daemon.core.scratch_hold_store import HoldListing, hold_status_lines

    empty = HoldListing(0, 0, None, HoldLimits(5, 9), ())
    assert hold_status_lines(empty) == [
        "Held scratch: held: 0 ids / 0 bytes (limits 5 ids / 9 bytes); oldest held: none; "
        "not counted in the scratch cap"
    ]
