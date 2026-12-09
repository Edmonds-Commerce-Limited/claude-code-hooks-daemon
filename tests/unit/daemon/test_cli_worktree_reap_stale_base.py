"""``worktree-reap`` says when its base branch is behind its remote-tracking ref (#536).

The reap predicate measures a worktree's commits against the LOCAL base branch.
A local default branch that has fallen behind origin makes every worktree merged
only on origin look unmerged, and the refusals alone give no hint why. The run
names the base commit and how far behind it is, so the operator knows to
fast-forward it before believing the refusals.
"""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.daemon.cli import cmd_worktree_reap

_ENV = {
    "GIT_AUTHOR_NAME": "Test Author",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test Author",
    "GIT_COMMITTER_EMAIL": "test@example.com",
    "PATH": "/usr/bin:/bin",
}


def _git(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(cwd), *args],
        check=True,
        capture_output=True,
        text=True,
        env={**_ENV, "HOME": str(cwd)},
    )
    return result.stdout.strip()


def _commit(repo: Path, filename: str) -> None:
    (repo / filename).write_text(f"{filename}\n", encoding="utf-8")
    _git(repo, "add", filename)
    _git(repo, "commit", "-m", f"add {filename}")


@pytest.fixture
def remote_and_clone(tmp_path: Path) -> tuple[Path, Path]:
    """A bare remote and a daemon-installed clone whose ``main`` tracks ``origin/main``."""
    seed = tmp_path / "seed"
    seed.mkdir()
    _git(seed, "init", "-b", "main")
    _commit(seed, "base.txt")
    remote = tmp_path / "remote.git"
    _git(tmp_path, "clone", "--bare", str(seed), str(remote))
    clone = tmp_path / "clone"
    _git(tmp_path, "clone", str(remote), str(clone))
    (clone / ".claude" / "hooks-daemon").mkdir(parents=True)
    return remote, clone


def _advance_remote(tmp_path: Path, remote: Path, commits: int) -> None:
    pusher = tmp_path / "pusher"
    _git(tmp_path, "clone", str(remote), str(pusher))
    for index in range(commits):
        _commit(pusher, f"remote_{index}.txt")
    _git(pusher, "push", "origin", "main")


def _args(repo: Path, **overrides: Any) -> argparse.Namespace:
    defaults: dict[str, Any] = {
        "project_root": repo,
        "base_branch": None,
        "reap": False,
        "only": None,
        "reap_branches": False,
    }
    defaults.update(overrides)
    return argparse.Namespace(**defaults)


class TestStaleBaseIsNamed:
    """A base behind its remote-tracking ref is reported with its commit and the gap."""

    def test_base_behind_origin_is_named_with_commit_and_count(
        self,
        tmp_path: Path,
        remote_and_clone: tuple[Path, Path],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        remote, clone = remote_and_clone
        _advance_remote(tmp_path, remote, commits=3)
        _git(clone, "fetch", "origin")
        base_tip = _git(clone, "rev-parse", "main")

        cmd_worktree_reap(_args(clone))

        out = capsys.readouterr().out
        assert "main" in out
        assert base_tip[:12] in out
        assert "3 commits behind origin/main" in out

    def test_one_commit_behind_is_singular(
        self,
        tmp_path: Path,
        remote_and_clone: tuple[Path, Path],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        remote, clone = remote_and_clone
        _advance_remote(tmp_path, remote, commits=1)
        _git(clone, "fetch", "origin")

        cmd_worktree_reap(_args(clone))

        assert "1 commit behind origin/main" in capsys.readouterr().out

    def test_base_in_sync_says_nothing_about_staleness(
        self,
        remote_and_clone: tuple[Path, Path],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _, clone = remote_and_clone

        assert cmd_worktree_reap(_args(clone)) == 0

        assert "behind" not in capsys.readouterr().out

    def test_base_with_no_upstream_says_nothing_about_staleness(
        self,
        remote_and_clone: tuple[Path, Path],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _, clone = remote_and_clone
        _git(clone, "branch", "--unset-upstream", "main")

        assert cmd_worktree_reap(_args(clone)) == 0

        assert "behind" not in capsys.readouterr().out
