"""Real-repository fixtures for the done-worktree reap (Plan 00665, Set 3, Task 3.2a).

A real repository with a bare ``origin``, a linked ``agent-*`` worktree whose branch is
merged (fast-forward) into a pushed ``main``, and a runner for ``worktree-reap --reap
--whole``. Nothing here mocks git. The seams the runner can inject are the ones the
design (DESIGN-done-worktree-reap.md) names: the clock, the ``st_dev`` read, the calling
session's own worktree, the process table and the git runner.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.scratch_hold_store import (
    HeldRecord,
    HoldLimits,
    HoldStore,
    hold_store_path,
)
from claude_code_hooks_daemon.core.whole_worktree_reap import OpenFiles
from claude_code_hooks_daemon.core.worktree_reaping import RunGit
from claude_code_hooks_daemon.daemon.cli import cmd_worktree_reap

NAME = "agent-done-1"
#: The clock of a run: two days on, so the quiet period and the grace have passed.
LATER = 48 * 3600.0
#: ``judged N of M listed; K skipped`` (design section 7).
JUDGED_LINE = re.compile(r"judged (\d+) of (\d+) listed; (\d+) skipped")


def git(repo: Path, *args: str) -> str:
    """Run real git in ``repo``; raises on a non-zero exit."""
    result = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    )
    return result.stdout


def git_environment(monkeypatch: pytest.MonkeyPatch, home: Path) -> None:
    """A fixed git identity and a private HOME, for an autouse fixture."""
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Test Author")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "test@example.com")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Test Author")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test@example.com")
    monkeypatch.setenv("HOME", str(home))


def make_repo(tmp_path: Path) -> Path:
    """``main`` pushed to a bare ``origin``; tool caches and ``untracked/`` are ignored."""
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    (repo / ".gitignore").write_text(
        "untracked/\n.claude/worktrees/\n.ruff_cache/\n__pycache__/\n.ansible/\n",
        encoding="utf-8",
    )
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-m", "Initial commit")
    bare = tmp_path / "origin.git"
    git(tmp_path, "init", "--bare", "-b", "main", str(bare))
    git(repo, "remote", "add", "origin", str(bare))
    git(repo, "push", "--quiet", "origin", "main")
    return repo


def worktree_of(repo: Path, name: str = NAME) -> Path:
    """The in-root path of the agent worktree called ``name``."""
    return repo / ".claude" / "worktrees" / name


def add_done_worktree(
    repo: Path, name: str = NAME, *, path: Path | None = None, tracked: str = "work.txt"
) -> Path:
    """A linked worktree on branch ``name`` whose one commit is merged into a pushed ``main``."""
    where = path if path is not None else worktree_of(repo, name)
    git(repo, "worktree", "add", "-b", name, str(where))
    (where / tracked).write_text(f"{name}\n", encoding="utf-8")
    git(where, "add", tracked)
    git(where, "commit", "-m", f"Work of {name}")
    git(repo, "merge", "--ff-only", name)
    git(repo, "push", "--quiet", "origin", "main")
    git(repo, "fetch", "--quiet", "origin")
    return where


def write(path: Path, text: str = "content\n") -> Path:
    """Write ``text`` to ``path``, making its parents."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def hold_store(repo: Path, *, max_ids: int = 2000) -> HoldStore:
    """The project's hold store, as the reap opens it."""
    return HoldStore(hold_store_path(repo), HoldLimits(max_ids, 2 * 1024**3))


def held(repo: Path) -> tuple[HeldRecord, ...]:
    """Every record in the project's hold store; empty when there is no store."""
    if not hold_store_path(repo).is_dir():
        return ()
    return hold_store(repo).list().records


def write_config(repo: Path, text: str) -> None:
    """Write the project config the run reads."""
    write(repo / ".claude" / "hooks-daemon.yaml", text)


def tree_names(root: Path) -> list[str]:
    """Every path under ``root``, relative, links not followed; what a move must not change."""
    found: list[str] = []
    for current, directories, files in os.walk(root):
        base = Path(current)
        found.extend(str((base / each).relative_to(root)) for each in (*directories, *files))
    return sorted(found)


def reap_args(**overrides: object) -> argparse.Namespace:
    """The arguments of ``worktree-reap --reap --whole``."""
    values: dict[str, object] = {
        "project_root": None,
        "base_branch": "main",
        "reap": True,
        "whole": True,
        "only": None,
        "reap_branches": False,
    }
    values.update(overrides)
    return argparse.Namespace(**values)


def land_more(repo: Path, worktree: Path, filename: str, text: str) -> None:
    """One more commit on the worktree's branch, merged (fast-forward) and pushed."""
    write(worktree / filename, text)
    git(worktree, "add", filename)
    git(worktree, "commit", "-m", f"Add {filename}")
    branch = git(worktree, "branch", "--show-current").strip()
    git(repo, "merge", "--ff-only", branch)
    git(repo, "push", "--quiet", "origin", "main")
    git(repo, "fetch", "--quiet", "origin")


def real_device(path: Path) -> int:
    """The ``st_dev`` of ``path``, not following a link: the default of the device seam."""
    return os.lstat(path).st_dev


def run_reap(
    repo: Path,
    *,
    now: Callable[[], float] | None = None,
    device_of: Callable[[Path], int] | None = None,
    own_worktree: Path | None = None,
    process_cwds: dict[int, Path] | None = None,
    run_fn: RunGit | None = None,
    before_reread: Callable[[Path], None] | None = None,
    open_files: OpenFiles | None = None,
    **overrides: object,
) -> int:
    """Run ``worktree-reap --reap --whole`` with every seam the design names."""
    args = reap_args(project_root=str(repo), **overrides)
    return cmd_worktree_reap(
        args,
        run_fn=run_fn,
        open_files_fn=lambda: open_files if open_files is not None else OpenFiles(),
        age_fn=lambda _p: 999_999.0,
        process_cwds_fn=lambda: process_cwds if process_cwds is not None else {1: Path("/x")},
        now_fn=now if now is not None else (lambda: time.time() + LATER),
        device_of_fn=device_of if device_of is not None else real_device,
        own_worktree_fn=lambda: own_worktree,
        before_reread_fn=before_reread,
    )


def line_for(out: str, name: str = NAME) -> str:
    """The last output line naming ``name``: its verdict, after any detail lines."""
    return [line for line in out.splitlines() if name in line][-1]
