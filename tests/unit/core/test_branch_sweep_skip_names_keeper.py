"""A merged worktree kept by fresh scratch is skipped naming the scratch, not its caches.

The disposal refuses scratch inside its TTL by design; the skip line used to lead with the
regenerable caches (which the disposal would delete) and hide the real keeper. Real
repositories.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_cleanup import clean_sweep

_ENV = {
    "GIT_AUTHOR_NAME": "Test Author",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test Author",
    "GIT_COMMITTER_EMAIL": "test@example.com",
    "PATH": "/usr/bin:/bin",
}
_CONFIG = BranchesConfig(default="main")
_NAME = "feature-held"
_CACHES = ("src/__pycache__", "tests/__pycache__", ".mypy_cache", ".ruff_cache", ".pytest_cache")


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env={**_ENV, "HOME": str(repo)},
    ).stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-b", "main")
    ignored = "untracked/\n.claude/worktrees/\n__pycache__/\n.*_cache/\n"
    (path / ".gitignore").write_text(ignored, encoding="utf-8")
    _git(path, "add", ".gitignore")
    _git(path, "commit", "-m", "Initial commit")
    return path


def _merged_worktree(repo: Path) -> Path:
    _git(repo, "checkout", "-q", "-b", _NAME)
    (repo / "work.txt").write_text("work\n", encoding="utf-8")
    _git(repo, "add", "work.txt")
    _git(repo, "commit", "-m", "Work")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "--no-ff", "-q", "-m", f"Merge {_NAME}", _NAME)
    worktree = repo / "untracked" / "worktrees" / _NAME
    _git(repo, "worktree", "add", str(worktree), _NAME)
    return worktree


def test_fresh_scratch_is_named_before_any_cache(repo: Path) -> None:
    worktree = _merged_worktree(repo)
    scratch = worktree / "untracked" / "scratch" / "s-now"
    scratch.mkdir(parents=True)
    (scratch / "notes.md").write_text("fresh\n", encoding="utf-8")
    for cache in _CACHES:
        (worktree / cache).mkdir(parents=True)
        (worktree / cache / "x.pyc").write_text("x\n", encoding="utf-8")

    report = clean_sweep(repo, _CONFIG, dry_run=False)

    (line,) = [each for each in report.skipped if each.startswith(f"{_NAME}:")]
    assert "scratch" in line
    assert "TTL" in line
    assert line.find("__pycache__") == -1 or line.index("scratch") < line.index("__pycache__")
    assert line.index("scratch") < line.index("holds")
    assert (scratch / "notes.md").read_text(encoding="utf-8") == "fresh\n"
    assert worktree.is_dir()
