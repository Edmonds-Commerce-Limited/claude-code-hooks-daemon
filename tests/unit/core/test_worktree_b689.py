"""Plan 00665 B689: other-side fix wording (B6) and a load-scaled ls-files budget (B8)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core import branch_cleanup
from claude_code_hooks_daemon.core.worktree_side import WorktreeSide, other_side_note
from claude_code_hooks_daemon.utils.git_repo import GIT_TIMED_OUT


def test_foreign_side_note_names_the_reap_fix() -> None:
    note = other_side_note(WorktreeSide.FOREIGN_SIDE)
    assert note is not None
    assert "run the reap inside the container" in note
    assert "host" in note


def _git_with(monkeypatch: pytest.MonkeyPatch, ls_files_code: int) -> list[float]:
    seen: list[float] = []

    def fake(cwd: Path, *args: str, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if args[0] == "ls-files":
            seen.append(kwargs["timeout"])
            return subprocess.CompletedProcess(["git", *args], ls_files_code, "", "")
        return subprocess.CompletedProcess(["git", *args], 0, "", "")

    monkeypatch.setattr(branch_cleanup, "run_git", fake)
    monkeypatch.setattr(
        branch_cleanup, "run_worktree_status", lambda _run, _path: fake(_path, "status")
    )
    monkeypatch.setattr(branch_cleanup, "scaled_timeout", lambda base, ceiling: 77.0)
    return seen


def test_ls_files_runs_under_the_load_scaled_budget(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen = _git_with(monkeypatch, 0)
    branch_cleanup.worktree_blocker_groups(tmp_path, ())
    assert seen == [77.0]


def test_a_timed_out_ls_files_still_refuses(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _git_with(monkeypatch, GIT_TIMED_OUT)
    dirty, ignored = branch_cleanup.worktree_blocker_groups(tmp_path, ())
    assert ignored == ()
    assert len(dirty) == 1 and "ls-files timed out" in dirty[0]
