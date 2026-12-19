"""``patch_equivalent`` excuses empty-tree commits only at the TOP of the branch (Plan 00666).

The same shape the delete decision uses (``branch_park.empty_top_run``): an empty commit
beneath real work is left where it is, so the count stays evidence for a refusal.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.daemon.branch_safety import patch_equivalent

_ENV = {
    "GIT_AUTHOR_NAME": "Test Author",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test Author",
    "GIT_COMMITTER_EMAIL": "test@example.com",
    "PATH": "/usr/bin:/bin",
}


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env={**_ENV, "HOME": str(repo)},
    ).stdout.strip()


def _content(repo: Path, name: str) -> None:
    (repo / f"{name}.txt").write_text(f"{name}\n", encoding="utf-8")
    _git(repo, "add", f"{name}.txt")
    _git(repo, "commit", "-q", "-m", f"add {name}")


def _empty(repo: Path, message: str) -> None:
    _git(repo, "commit", "-q", "--allow-empty", "-m", message)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-q", "-b", "main")
    _content(path, "base")
    return path


def _land_by_cherry_pick(repo: Path, branch: str) -> None:
    """Put ``branch``'s newest content commit on main as a new commit (patch-equivalent)."""
    _git(repo, "checkout", "-q", "main")
    _content(repo, "diverge")
    _git(repo, "cherry-pick", branch)


def test_an_empty_commit_at_the_top_is_not_unique(repo: Path) -> None:
    _git(repo, "checkout", "-q", "-b", "work")
    _content(repo, "work")
    _empty(repo, "nothing")
    _land_by_cherry_pick(repo, "work~1")
    assert patch_equivalent(repo, "main", "work") == (True, 0)


def test_an_empty_commit_beneath_real_work_is_still_unique(repo: Path) -> None:
    _git(repo, "checkout", "-q", "-b", "work")
    _empty(repo, "nothing")
    _content(repo, "work")
    _land_by_cherry_pick(repo, "work")
    equivalent, unique = patch_equivalent(repo, "main", "work")
    assert (equivalent, unique) == (False, 1)
