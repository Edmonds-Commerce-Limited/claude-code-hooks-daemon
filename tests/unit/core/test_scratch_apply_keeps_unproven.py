"""The apply core deletes only what is proven to hold no value (GitHub #857).

A due entry judged UNCERTAIN (a file no no-value proof covers) or REFERENCED (a
tracked file names it) may be real work: it is kept, and reported with its
verdict so a person can see why. A DISPOSABLE entry is still removed.
"""

from __future__ import annotations

import time
from pathlib import Path

from claude_code_hooks_daemon.core.scratch_apply import ScratchApplyResult, apply_expired_scratch
from tests.support.scratch_tree import GitProject, build_git_project, commit_file

_DAY = 86400.0


def _project_with_hooks_dir(tmp_path: Path) -> GitProject:
    gp = build_git_project(tmp_path)
    (gp.project / ".claude" / "hooks-daemon").mkdir(parents=True)
    return gp


def _apply(gp: GitProject, now: float) -> ScratchApplyResult:
    return apply_expired_scratch(
        gp.project, wall_clock=lambda: now, process_cwds=lambda: {1: Path("/elsewhere")}
    )


def _age(gp: GitProject, rel: str, now: float) -> None:
    gp.tree.set_tree_mtime(rel, now - 5 * _DAY)


def _skip_reason(result: ScratchApplyResult, name: str) -> str:
    return next(reason for entry, reason in result.skipped if entry == name)


def test_a_due_uncertain_entry_is_kept_and_reported(tmp_path: Path) -> None:
    gp = _project_with_hooks_dir(tmp_path)
    now = time.time() + 3 * _DAY
    gp.tree.file("draft/work-in-progress.py", b"def unfinished():\n    return 42\n")
    _age(gp, "draft", now)
    result = _apply(gp, now)
    assert (gp.tree.root / "draft" / "work-in-progress.py").exists()
    assert "draft" not in result.removed
    assert "UNCERTAIN" in _skip_reason(result, "draft")


def test_a_due_referenced_entry_is_kept_and_reported(tmp_path: Path) -> None:
    gp = _project_with_hooks_dir(tmp_path)
    commit_file(gp.project, "docs/ref.md", "evidence in untracked/scratch/evidence.log\n")
    now = time.time() + 3 * _DAY
    gp.tree.file("evidence.log", b"the run that proved it\n")
    _age(gp, "evidence.log", now)
    result = _apply(gp, now)
    assert (gp.tree.root / "evidence.log").exists()
    assert "evidence.log" not in result.removed
    assert "REFERENCED" in _skip_reason(result, "evidence.log")


def test_a_due_disposable_entry_is_still_removed(tmp_path: Path) -> None:
    gp = _project_with_hooks_dir(tmp_path)
    now = time.time() + 3 * _DAY
    gp.tree.file("old.log", b"noise\n")
    _age(gp, "old.log", now)
    result = _apply(gp, now)
    assert result.removed == ("old.log",)
    assert not (gp.tree.root / "old.log").exists()


def test_only_the_disposable_one_of_three_due_entries_is_removed(tmp_path: Path) -> None:
    gp = _project_with_hooks_dir(tmp_path)
    commit_file(gp.project, "docs/ref.md", "see untracked/scratch/kept.log\n")
    now = time.time() + 3 * _DAY
    gp.tree.file("kept.log", b"referenced\n")
    gp.tree.file("notes/plan-draft.py", b"x = 1\n")
    gp.tree.file("gone.log", b"noise\n")
    for rel in ("kept.log", "notes", "gone.log"):
        _age(gp, rel, now)
    result = _apply(gp, now)
    assert result.removed == ("gone.log",)
    assert {entry for entry, _reason in result.skipped} >= {"kept.log", "notes"}
    assert (gp.tree.root / "kept.log").exists()
    assert (gp.tree.root / "notes" / "plan-draft.py").exists()
