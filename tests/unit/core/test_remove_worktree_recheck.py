"""A worktree removal reads the loss check again as its last step (Plan 00665 B11, N734)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.branch_cleanup import _remove_worktree


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def worktree(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    (root / ".gitignore").write_text("untracked/\n")
    _git(root, "add", ".gitignore")
    _git(root, "commit", "-q", "-m", "root")
    _git(root, "branch", "done")
    tree = tmp_path / "wt"
    _git(root, "worktree", "add", str(tree), "done")
    return root, tree


def test_a_clean_worktree_is_removed(worktree: tuple[Path, Path]) -> None:
    root, tree = worktree
    assert _remove_worktree(root, tree, regenerable=[]) is None
    assert not tree.exists()


def test_a_note_written_after_the_first_check_keeps_the_worktree(
    worktree: tuple[Path, Path],
) -> None:
    root, tree = worktree
    note = tree / "untracked" / "scratch" / "late.txt"
    note.parent.mkdir(parents=True)
    note.write_text("unsaved\n")
    refusal = _remove_worktree(root, tree, regenerable=[])
    assert refusal is not None
    assert "untracked/scratch/" in refusal
    assert note.read_text() == "unsaved\n"


def test_an_unreadable_check_keeps_the_worktree(
    worktree: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    from claude_code_hooks_daemon.core import branch_cleanup

    root, tree = worktree
    monkeypatch.setattr(
        branch_cleanup, "worktree_blockers", lambda *_a: ("<git status failed: x>",)
    )
    assert _remove_worktree(root, tree, regenerable=[]) is not None
    assert tree.exists()
