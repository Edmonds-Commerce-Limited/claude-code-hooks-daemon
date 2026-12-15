"""A removal or cleanliness status read ignores ``status.showUntrackedFiles=no``.

With that repository setting, ``git status --porcelain`` hides untracked files, so a
removal gate reading it saw no blocker and deleted work never added. Every status read
that feeds a removal decision names ``--untracked-files=all`` itself.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from claude_code_hooks_daemon.core.branch_cleanup import worktree_blockers
from claude_code_hooks_daemon.utils.git_repo import run_git, run_worktree_status

_DONE = subprocess.CompletedProcess


def _git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True
    )
    return done.stdout


def _worktree(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    (repo / "a.txt").write_text("a\n", encoding="utf-8")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-q", "-m", "init")
    tree = tmp_path / "wt"
    _git(repo, "worktree", "add", "-q", "-b", "topic", str(tree))
    return tree


def test_status_read_names_untracked_files_all(tmp_path: Path) -> None:
    seen: list[tuple[str, ...]] = []

    def record(cwd: Path, *args: str, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen.append(args)
        return _DONE(["git"], 0, "", "")

    run_worktree_status(record, tmp_path)
    assert "--untracked-files=all" in seen[0]


def test_an_untracked_file_is_a_blocker_when_the_repository_hides_untracked(
    tmp_path: Path,
) -> None:
    tree = _worktree(tmp_path)
    _git(tree, "config", "status.showUntrackedFiles", "no")
    (tree / "work.txt").write_text("unsaved work\n", encoding="utf-8")
    assert run_git(tree, "status", "--porcelain").stdout.strip() == ""

    blockers = worktree_blockers(tree, [])

    assert any("work.txt" in each for each in blockers)
