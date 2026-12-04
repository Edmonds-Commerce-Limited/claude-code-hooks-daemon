"""Synthetic projects for the ``project-census`` tests (Plan 00646 Task 4.2).

Every name is invented. Nothing here resembles a real project, client or team.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import Final, Literal

from tests.support.git_fixtures import commit_content, run_git

FOREIGN_ROOT: Final[str] = "/nonexistent-foreign-root"

Layout = Literal["client", "self"]


def make_project(base: Path, name: str, layout: Layout = "client") -> Path:
    """A git checkout with one commit, laid out as a daemon install of ``layout``."""
    repo = base / name
    repo.mkdir(parents=True)
    run_git(repo, "init", "-b", "main")
    run_git(repo, "config", "user.email", "t@example.com")
    run_git(repo, "config", "user.name", "t")
    commit_content(repo, "init")
    if layout == "client":
        (repo / ".claude" / "hooks-daemon").mkdir(parents=True)
    else:
        (repo / "src" / "claude_code_hooks_daemon").mkdir(parents=True)
        (repo / ".claude").mkdir()
        (repo / ".claude" / "hooks-daemon.yaml").write_text("version: '2.0'\n", encoding="utf-8")
    return repo


def add_worktree(repo: Path, name: str) -> Path:
    """A linked worktree on a new branch, under ``<repo>/wts``."""
    path = repo / "wts" / name
    run_git(repo, "worktree", "add", "-b", name, str(path))
    return path


def foreignise(repo: Path, worktree: Path, name: str) -> str:
    """Rewrite both link files as if the other side of a shared checkout made it."""
    recorded = f"{FOREIGN_ROOT}/wts/{name}"
    (worktree / ".git").write_text(f"gitdir: {FOREIGN_ROOT}/.git/worktrees/{name}\n")
    (repo / ".git" / "worktrees" / name / "gitdir").write_text(f"{recorded}/.git\n")
    return recorded


def snapshot(tree: Path) -> dict[str, tuple[int, int]]:
    """``{relative path: (mtime_ns, size)}`` of every entry under ``tree``."""
    seen: dict[str, tuple[int, int]] = {}
    for current, dirs, files in os.walk(tree):
        for entry in [*dirs, *files]:
            path = Path(current) / entry
            info = path.lstat()
            seen[str(path.relative_to(tree))] = (info.st_mtime_ns, info.st_size)
    return seen


def make_read_only(tree: Path) -> None:
    """``chmod -R a-w`` (a no-op for root, which is why callers also take a snapshot)."""
    for current, dirs, files in os.walk(tree):
        for entry in [*dirs, *files]:
            path = Path(current) / entry
            if not path.is_symlink():
                path.chmod(path.stat().st_mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))
    tree.chmod(tree.stat().st_mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))


def make_writable(tree: Path) -> None:
    """Undo :func:`make_read_only` so the temporary directory can be removed."""
    tree.chmod(tree.stat().st_mode | stat.S_IWUSR)
    for current, dirs, files in os.walk(tree):
        for entry in [*dirs, *files]:
            path = Path(current) / entry
            if not path.is_symlink():
                path.chmod(path.stat().st_mode | stat.S_IWUSR)
