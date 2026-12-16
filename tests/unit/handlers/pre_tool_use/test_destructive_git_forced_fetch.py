"""A forced fetch into an existing local branch is refused when it would drop the old tip.

`sq` holds a commit (`only-on-sq`) that `main~1` lacks; `behind` is an ancestor of `main`.
Real throwaway repository; the handler's own `matches` is the judge.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler

_IDENTITY = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid")


def _git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", *_IDENTITY, *args], cwd=cwd, capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


def _commit(repo: Path, name: str) -> None:
    (repo / name).write_text(name)
    _git(repo, "add", name)
    _git(repo, "commit", "-q", "-m", name)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    work = tmp_path / "work"
    _git(tmp_path, "init", "-q", "-b", "main", str(work))
    _commit(work, "base")
    _git(work, "branch", "behind")
    _commit(work, "second")
    _git(work, "switch", "-q", "-c", "sq", "HEAD~1")
    _commit(work, "only-on-sq")
    _git(work, "switch", "-q", "main")
    _git(work, "remote", "add", "origin", str(work))
    return work


def _matches(command: str, repo: Path) -> bool:
    hook: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(repo),
    }
    return DestructiveGitHandler().matches(hook)


@pytest.mark.parametrize(
    "command",
    [
        "git fetch . +main~1:sq",
        "git fetch . +main:sq",
        "git fetch . +main:refs/heads/sq",
        "git fetch -f . main:sq",
        "git fetch --force . main:sq",
        "git fetch --update-head-ok . +main:sq",
        "git fetch -u . +main:sq",
        "git fetch -fu . main:sq",
        "git fetch --update-head-ok --force . main:refs/heads/sq",
        "git fetch origin +main:refs/heads/sq",
        "git fetch origin +main:sq",
        "git fetch -f origin main:refs/heads/sq",
        "git fetch --force origin main:refs/heads/sq",
        "git fetch --update-head-ok origin +main:refs/heads/sq",
    ],
)
def test_a_forced_fetch_that_drops_the_old_tip_is_refused(repo: Path, command: str) -> None:
    assert _matches(command, repo) is True


@pytest.mark.parametrize(
    "command",
    [
        "git fetch . +main:behind",
        "git fetch --force . main:refs/heads/behind",
        "git fetch -f . main~1:behind",
        "git fetch --update-head-ok . +main:behind",
        "git fetch origin main:refs/heads/sq",
        "git fetch origin",
        "git fetch --update-head-ok origin main:sq",
    ],
)
def test_a_fast_forward_or_unforced_fetch_is_allowed(repo: Path, command: str) -> None:
    assert _matches(command, repo) is False
