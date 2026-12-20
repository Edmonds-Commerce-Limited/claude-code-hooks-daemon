"""``delete-branch`` accepts a branch's own live remote copy at EXACTLY its tip (GitHub #817).

Real git with a bare origin. The proof is the live ``ls-remote`` listing. The remote copy
keeps its own guards: after the local delete, ``--remote-only`` on it is still refused.
"""

from __future__ import annotations

import argparse
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
from tests.support.git_fixtures import git_setup_timeout, run_git

from claude_code_hooks_daemon.daemon.cli import cmd_delete_branch

_EXIT_REFUSED = 1


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    """A clone of a bare origin; ``wip`` is pushed (with upstream) and not merged."""
    origin = tmp_path / "origin.git"
    work = tmp_path / "work"
    run_git(tmp_path, "init", "--bare", "--initial-branch=main", str(origin))
    run_git(tmp_path, "init", "--initial-branch=main", str(work))
    (work / ".claude" / "hooks-daemon").mkdir(parents=True)
    run_git(work, "config", "user.email", "t@example.invalid")
    run_git(work, "config", "user.name", "Tester")
    run_git(work, "config", "commit.gpgsign", "false")
    run_git(work, "remote", "add", "origin", str(origin))
    run_git(work, "commit", "--allow-empty", "-m", "base")
    run_git(work, "push", "-u", "origin", "main")
    run_git(work, "remote", "set-head", "origin", "main")
    run_git(work, "checkout", "-q", "-b", "wip", "main")
    (work / "wip.txt").write_text("wip\n", encoding="utf-8")
    run_git(work, "add", "wip.txt")
    run_git(work, "commit", "-m", "wip")
    run_git(work, "push", "-u", "origin", "wip")
    run_git(work, "checkout", "-q", "main")
    return work


def _args(repo: Path, branches: list[str], **overrides: Any) -> argparse.Namespace:
    defaults: dict[str, Any] = {
        "project_root": repo,
        "branches": branches,
        "protected_ref": None,
        "dry_run": False,
        "format": "text",
        "remote_only": False,
    }
    defaults.update(overrides)
    return argparse.Namespace(**defaults)


def _out(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=git_setup_timeout(),
    ).stdout.strip()


def _local(repo: Path, name: str) -> str:
    return _out(repo, "branch", "--list", name)


def _remote_heads(repo: Path) -> str:
    return _out(repo, "ls-remote", "--heads", "origin")


def test_an_own_copy_at_the_exact_tip_deletes_the_local_branch(
    clone: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tip = _out(clone, "rev-parse", "refs/heads/wip")
    assert cmd_delete_branch(_args(clone, ["wip"])) == 0
    out = capsys.readouterr().out
    assert "own remote copy origin/wip" in out
    assert re.search(rf"git branch wip {tip}", out), out
    assert not _local(clone, "wip")
    assert "refs/heads/wip" in _remote_heads(clone)


def test_the_remote_copy_is_still_refused_after_the_local_delete(
    clone: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The own copy is not a holder for itself: deleting origin/wip needs its own proof."""
    assert cmd_delete_branch(_args(clone, ["wip"])) == 0
    capsys.readouterr()
    assert cmd_delete_branch(_args(clone, ["wip"], remote_only=True)) == _EXIT_REFUSED
    assert "refs/heads/wip" in _remote_heads(clone)


def test_the_remote_copy_is_refused_before_the_local_delete_too(clone: Path) -> None:
    assert cmd_delete_branch(_args(clone, ["wip"], remote_only=True)) == _EXIT_REFUSED
    assert "refs/heads/wip" in _remote_heads(clone)
    assert _local(clone, "wip")


def test_an_own_copy_that_is_ahead_does_not_prove_the_local_delete(
    clone: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run_git(clone, "checkout", "-q", "-b", "side", "wip")
    (clone / "more.txt").write_text("more\n", encoding="utf-8")
    run_git(clone, "add", "more.txt")
    run_git(clone, "commit", "-m", "more")
    run_git(clone, "push", "origin", "side:wip")
    run_git(clone, "checkout", "-q", "main")
    run_git(clone, "branch", "-q", "-D", "side")
    assert cmd_delete_branch(_args(clone, ["wip"])) == _EXIT_REFUSED
    captured = capsys.readouterr()
    assert "ahead of this tip" in captured.out
    assert _local(clone, "wip")


def test_a_branch_whose_own_copy_was_deleted_is_refused(clone: Path) -> None:
    run_git(clone, "push", "origin", "--delete", "wip")
    assert cmd_delete_branch(_args(clone, ["wip"])) == _EXIT_REFUSED
    assert _local(clone, "wip")
