"""Scratch alone is archivable; scratch beside anything else is not (Plan 00646 Task 2.1 review)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.branch_cleanup import scratch_only, worktree_verdict_of
from claude_code_hooks_daemon.core.worktree_verdict import KeepReason, VerdictKind


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GIT_AUTHOR_NAME", "T")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "t@example.com")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "T")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "t@example.com")
    monkeypatch.setenv("HOME", str(tmp_path))


def _repo(tmp_path: Path, *, ignore_untracked: bool) -> Path:
    root = tmp_path / "main"
    (root / "untracked").mkdir(parents=True)
    _git(root, "init", "-q", "-b", "main")
    (root / "untracked" / "keep.txt").write_text("tracked\n", encoding="utf-8")
    if ignore_untracked:
        (root / ".gitignore").write_text("untracked/scratch/\n", encoding="utf-8")
        _git(root, "add", ".gitignore")
    _git(root, "add", "-f", "untracked/keep.txt")
    _git(root, "commit", "-q", "-m", "base")
    return root


def _scratch(root: Path) -> None:
    scratch = root / "untracked" / "scratch"
    scratch.mkdir(parents=True)
    (scratch / "note.txt").write_text("n\n", encoding="utf-8")


class TestScratchOnly:
    def test_ignored_scratch_alone_is_archived_first(self, tmp_path: Path) -> None:
        root = _repo(tmp_path, ignore_untracked=True)
        _scratch(root)
        assert scratch_only(root, ()) is True
        verdict = worktree_verdict_of(root, ())
        assert verdict.kind is VerdictKind.REMOVE
        assert verdict.scratch_first is True

    def test_scratch_that_git_sees_as_dirty_is_kept(self, tmp_path: Path) -> None:
        root = _repo(tmp_path, ignore_untracked=False)
        _scratch(root)
        # git status reports `?? untracked/scratch/`: a dirty path, not an ignored entry.
        assert scratch_only(root, ()) is False
        verdict = worktree_verdict_of(root, ())
        assert verdict.kind is VerdictKind.KEEP
        assert verdict.keep is KeepReason.DIRTY

    def test_scratch_beside_a_dirty_path_is_kept(self, tmp_path: Path) -> None:
        root = _repo(tmp_path, ignore_untracked=True)
        _scratch(root)
        (root / "wip.txt").write_text("wip\n", encoding="utf-8")
        verdict = worktree_verdict_of(root, ())
        assert verdict.kind is VerdictKind.KEEP
        assert verdict.scratch_first is False
