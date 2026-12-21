"""A reflog-only commit whose patch is on the default under another parent is saved (#832).

Shape 1: a one-parent commit A, rewritten onto a different parent to make B, where B is the
worktree's current HEAD and is on the default branch. Shape 2: a reflog-only clean merge of
two commits the default already holds. Negative controls prove the comparison stays strict.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.scratch_worktree_release import unheld_reflog_commit
from claude_code_hooks_daemon.utils.git_repo import run_git
from tests.support.git_fixtures import git_setup_timeout


def git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        timeout=git_setup_timeout(),
    )
    return done.stdout.strip()


def _commit_file(cwd: Path, name: str, text: str, message: str) -> str:
    (cwd / name).write_text(text)
    git(cwd, "add", name)
    git(cwd, "commit", "-q", "-m", message)
    return git(cwd, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    git(path, "init", "-q", "-b", "main")
    git(path, "config", "user.email", "t@example.com")
    git(path, "config", "user.name", "t")
    git(path, "config", "commit.gpgsign", "false")
    _commit_file(path, "f.txt", "base\n", "base")
    return path


def _unheld(tree: Path) -> str | None:
    return unheld_reflog_commit(lambda *argv: run_git(tree, *argv), landed_on=("main",))


def _rewritten(
    repo: Path, work_text: str = "work\n", landed_text: str = "work\n"
) -> tuple[Path, str]:
    """A detached worktree whose reflog holds A (on ``base``) and whose HEAD is B on main.

    B carries A's patch (``landed_text`` for the file) on top of a different parent.
    """
    base = git(repo, "rev-parse", "HEAD")
    tree = repo / "untracked" / "worktrees" / "det"
    git(repo, "worktree", "add", "-q", "--detach", str(tree), base)
    lost = _commit_file(tree, "work.txt", work_text, "the work")
    _commit_file(repo, "other.txt", "other\n", "main moves")
    _commit_file(repo, "work.txt", landed_text, "the work")
    landed = git(repo, "rev-parse", "HEAD")
    _commit_file(repo, "later.txt", "later\n", "main moves again")
    git(tree, "checkout", "-q", "--detach", landed)
    return tree, lost


def test_a_rewritten_commit_whose_patch_is_the_current_head_on_the_default_is_saved(
    repo: Path,
) -> None:
    tree, lost = _rewritten(repo)
    assert git(tree, "cherry", "main", lost).startswith("-")
    assert _unheld(tree) == ""


def test_a_rewritten_commit_whose_patch_is_not_on_the_default_is_reported(repo: Path) -> None:
    base = git(repo, "rev-parse", "HEAD")
    tree = repo / "untracked" / "worktrees" / "det"
    git(repo, "worktree", "add", "-q", "--detach", str(tree), base)
    lost = _commit_file(tree, "work.txt", "work\n", "the work")
    landed = _commit_file(repo, "other.txt", "other\n", "main moves")
    git(tree, "checkout", "-q", "--detach", landed)
    assert _unheld(tree) == lost


def test_a_rewritten_commit_differing_only_in_whitespace_is_reported(repo: Path) -> None:
    tree, lost = _rewritten(repo, work_text="work \n", landed_text="work\n")
    assert _unheld(tree) == lost


def _reapplied(repo: Path, text: str) -> tuple[Path, str]:
    """A reflog-only A whose parent is past the merge-base: main took the patch, then moved on.

    B (the patch) sits BEFORE the merge-base of main and A, so ``main...A`` never lists it.
    """
    base = git(repo, "rev-parse", "HEAD")
    tree = repo / "untracked" / "worktrees" / "det"
    git(repo, "worktree", "add", "-q", "--detach", str(tree), base)
    _commit_file(repo, "w.txt", "work\n", "the work")
    git(repo, "rm", "-q", "w.txt")
    git(repo, "commit", "-q", "-m", "drop it again")
    git(tree, "checkout", "-q", "--detach", "main")
    lost = _commit_file(tree, "w.txt", text, "the work")
    git(tree, "checkout", "-q", "--detach", "main")
    return tree, lost


def test_a_commit_whose_patch_is_older_than_its_merge_base_with_the_default_is_saved(
    repo: Path,
) -> None:
    tree, _lost = _reapplied(repo, "work\n")
    assert _unheld(tree) == ""


def test_an_older_twin_that_differs_in_whitespace_is_still_reported(repo: Path) -> None:
    tree, lost = _reapplied(repo, "work \n")
    assert _unheld(tree) == lost


def _merge_worktree(repo: Path, *, evil: bool) -> tuple[Path, str]:
    """A detached worktree whose reflog holds a merge of two commits main already holds."""
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "switch", "-q", "-c", "side", base)
    side = _commit_file(repo, "b.txt", "b\n", "side")
    git(repo, "switch", "-q", "main")
    _commit_file(repo, "a.txt", "a\n", "other")
    other = git(repo, "rev-parse", "HEAD")
    git(repo, "merge", "-q", "--no-ff", "-m", "merge", "side")
    git(repo, "branch", "-q", "-D", "side")
    tree = repo / "untracked" / "worktrees" / "det"
    git(repo, "worktree", "add", "-q", "--detach", str(tree), base)
    if evil:
        (tree / "evil.txt").write_text("smuggled\n")
        git(tree, "checkout", "-q", "--detach", other)
        git(tree, "merge", "-q", "--no-ff", "--no-commit", side)
        git(tree, "add", "evil.txt")
        git(tree, "commit", "-q", "-m", "evil merge")
    else:
        git(tree, "checkout", "-q", "--detach", other)
        git(tree, "merge", "-q", "--no-ff", "-m", "re-merge", side)
    lost = git(tree, "rev-parse", "HEAD")
    git(tree, "checkout", "-q", "--detach", base)
    return tree, lost


def test_a_reflog_only_clean_merge_of_two_landed_parents_is_saved(repo: Path) -> None:
    tree, _ = _merge_worktree(repo, evil=False)
    assert _unheld(tree) == ""


def test_a_reflog_only_merge_with_an_added_file_is_reported(repo: Path) -> None:
    tree, lost = _merge_worktree(repo, evil=True)
    assert _unheld(tree) == lost


def _commit_bytes(cwd: Path, name: str, data: bytes, message: str) -> str:
    (cwd / name).write_bytes(data)
    git(cwd, "add", name)
    git(cwd, "commit", "-q", "-m", message)
    return git(cwd, "rev-parse", "HEAD")


def _binary(repo: Path, work: bytes, landed: bytes) -> tuple[Path, str]:
    """A reflog-only binary change A, and main's own change to the same path on another parent."""
    base = git(repo, "rev-parse", "HEAD")
    tree = repo / "untracked" / "worktrees" / "det"
    git(repo, "worktree", "add", "-q", "--detach", str(tree), base)
    lost = _commit_bytes(tree, "blob.bin", work, "the work")
    _commit_file(repo, "other.txt", "other\n", "main moves")
    landed_sha = _commit_bytes(repo, "blob.bin", landed, "main's blob")
    git(tree, "checkout", "-q", "--detach", landed_sha)
    return tree, lost


def test_a_different_binary_change_to_the_same_path_is_reported(repo: Path) -> None:
    # Review of #832: without --binary every change to a binary file reads as the same
    # "Binary files differ" text, so any main commit touching the path looked like a twin.
    tree, lost = _binary(repo, b"\x00\x01UNSAVED-WORK\x02", b"\x00\x01SOMETHING-ELSE\x02")
    assert _unheld(tree) == lost


def test_an_identical_binary_change_on_another_parent_is_saved(repo: Path) -> None:
    tree, _lost = _binary(repo, b"\x00\x01SAME-BYTES\x02", b"\x00\x01SAME-BYTES\x02")
    assert _unheld(tree) == ""
