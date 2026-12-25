"""A chain of branch switches is no discard (GitHub #815).

After a plain switch or a plain fetch a local branch and a full commit id still name what they
named before, so the switch behind it is read as the one alone is. A name read from ``HEAD``,
or one the fetch may bring, is not.
"""

from __future__ import annotations

import shutil
import subprocess
from itertools import product
from pathlib import Path

import pytest

from claude_code_hooks_daemon.constants import Timeout
from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.test", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
        timeout=Timeout.GIT_WORKTREE,
    ).stdout.strip()


@pytest.fixture
def base(tmp_path: Path) -> Path:
    """Two repositories, ``aa`` and ``bb``, each with ``main``, ``topic`` and the file ``f``."""
    for name in ("aa", "bb"):
        repo = tmp_path / name
        repo.mkdir()
        _git(repo, "init", "-q", "-b", "main")
        (repo / "f").write_text("1\n")
        _git(repo, "add", "f")
        _git(repo, "commit", "-q", "-m", "one")
        _git(repo, "switch", "-q", "-c", "topic")
        (repo / "g").write_text("2\n")
        _git(repo, "add", "g")
        _git(repo, "commit", "-q", "-m", "two")
        _git(repo, "switch", "-q", "main")
    return tmp_path


def _refused(where: Path, command: str) -> bool:
    handler = DestructiveGitHandler()
    event = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(where)}
    return handler.matches(event) and handler.handle(event).decision is Decision.DENY


@pytest.mark.parametrize(
    "command",
    [
        "git -C aa status --short && git -C aa checkout main && git -C bb checkout topic",
        "git -C aa checkout main && git -C bb checkout topic",
        "git -C aa switch topic && git -C bb checkout topic",
        "cd aa && git checkout topic && git checkout main",
        "cd aa && git checkout topic; git checkout -q main",
        "cd aa && git checkout -b new && git checkout main",
        "cd aa && git switch -c new && git checkout topic",
        "cd aa && git fetch origin main && git checkout --detach {topic}",
        "cd aa && git fetch -q --prune && git checkout {topic}",
        "cd aa && git fetch origin && git checkout topic",
    ],
)
def test_a_switch_after_a_switch_or_a_fetch_is_allowed(base: Path, command: str) -> None:
    topic = _git(base / "aa", "rev-parse", "topic")
    assert not _refused(base, command.replace("{topic}", topic))


@pytest.mark.parametrize(
    "command",
    [
        "git checkout topic && git checkout f",
        "git checkout topic && git checkout -- f",
        "git checkout topic && git checkout -f main",
        "git checkout topic && git checkout .",
        "git checkout topic && git checkout HEAD~1",
        "git checkout f && git checkout topic",
        "git checkout -f main && git checkout topic",
        "git checkout -B topic main && git checkout topic",
        "git switch -C topic main && git checkout topic",
        "git switch --discard-changes topic && git checkout main",
        "git fetch origin && git checkout newer",
        "git fetch origin main:topic && git checkout topic",
        "git fetch origin && git checkout origin/main",
        "git -c remote.origin.fetch=x fetch && git checkout topic",
        "git branch -f topic main && git checkout topic",
        "make && git checkout topic",
        "git fetch origin & git checkout main~0",
        "git checkout main & git fetch -q",
        "git fetch -q & git checkout topic",
        "git checkout topic & git checkout main",
        "git checkout main | git checkout topic",
        "(git checkout main; git checkout topic)",
    ],
)
def test_any_other_chain_stays_refused(base: Path, command: str) -> None:
    assert _refused(base / "aa", command)


@pytest.mark.parametrize("first", ["git checkout main", "git fetch origin"])
def test_a_local_file_the_later_switch_would_write_over_stays_refused(
    base: Path, first: str
) -> None:
    (base / "aa" / "g").write_text("mine\n")
    (base / "aa" / ".git" / "info" / "exclude").write_text("g\n")
    assert _refused(base / "aa", f"{first} && git checkout topic")


def test_no_allowed_chain_loses_a_local_file(tmp_path: Path) -> None:
    """Every chain of two switches over branches that do and do not track two files is run.

    What stands on disk before it, ignored by git, stands there with the same bytes after it.
    """
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "none")
    (origin / "f").write_text("1\n")
    _git(origin, "add", "f")
    _git(origin, "commit", "-q", "-m", "one")
    (origin / ".git" / "info" / "exclude").write_text("x\ny\n")
    tracked = {"none": "", "only-x": "x", "only-y": "y", "both": "xy"}
    for branch, names in tracked.items():
        if names:
            _git(origin, "switch", "-q", "-c", branch, "none")
            for name in names:
                (origin / name).write_text(f"{name} of git\n")
            _git(origin, "add", "-f", *names)
            _git(origin, "commit", "-q", "-m", branch)
    allowed = 0
    for number, (start, first, second) in enumerate(product(tracked, repeat=3)):
        repo = tmp_path / str(number)
        shutil.copytree(origin, repo)
        _git(repo, "switch", "-q", start)
        mine = [name for name in "xy" if name not in tracked[start]]
        for name in mine:
            (repo / name).write_text("mine\n")
        command = f"git checkout -q {first} && git checkout -q {second}"
        if _refused(repo, command):
            continue
        allowed += 1
        subprocess.run(["bash", "-c", command], cwd=repo, check=True, timeout=Timeout.GIT_WORKTREE)
        for name in mine:
            assert (repo / name).read_text() == "mine\n", (start, command)
    # Refusing everything would prove nothing.
    assert allowed >= 20


def test_a_fetch_that_may_move_local_branches_stays_refused(base: Path) -> None:
    _git(base / "aa", "remote", "add", "origin", str(base / "bb"))
    assert not _refused(base / "aa", "git fetch origin && git checkout topic")
    _git(base / "aa", "config", "remote.origin.fetch", "+refs/heads/*:refs/heads/*")
    assert _refused(base / "aa", "git fetch origin && git checkout topic")


def test_the_refusal_names_the_command_that_only_switches(base: Path) -> None:
    handler = DestructiveGitHandler()
    event = {
        "tool_name": "Bash",
        "tool_input": {"command": "make && git checkout topic"},
        "cwd": str(base / "aa"),
    }
    assert handler.matches(event)
    assert "git switch --detach <commit>" in (handler.handle(event).reason or "")
