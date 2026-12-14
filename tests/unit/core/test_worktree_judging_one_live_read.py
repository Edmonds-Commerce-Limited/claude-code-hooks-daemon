"""The hook-time worktree check reads the remote ONCE, briefly, and unread proves nothing."""

from __future__ import annotations

import os
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

import claude_code_hooks_daemon.core.branch_delete_decision as decision_module
from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.worktree_judging import (
    collect_verdicts,
    worktree_summary_lines,
)
from claude_code_hooks_daemon.core.worktree_verdict import VerdictKind
from claude_code_hooks_daemon.utils.git_repo import GIT_TIMED_OUT

_CONFIG = BranchesConfig(default="main")
#: The hook-time listing must finish well inside a hook's budget.
_SHORT = 5


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    )
    return done.stdout


def _elsewhere() -> dict[int, Path]:
    return {1: Path("/elsewhere")}


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GIT_AUTHOR_NAME", "T")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "t@example.com")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "T")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "t@example.com")
    monkeypatch.setenv("HOME", str(tmp_path))


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    """A clone of a bare origin with a pushed main and three worktrees ahead of it."""
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    work = tmp_path / "work"
    _git(tmp_path, "clone", "-q", str(origin), str(work))
    _git(work, "checkout", "-q", "-B", "main")
    (work / ".gitignore").write_text("untracked/\n", encoding="utf-8")
    (work / "base.txt").write_text("base\n", encoding="utf-8")
    _git(work, "add", "base.txt", ".gitignore")
    _git(work, "commit", "-q", "-m", "base")
    _git(work, "push", "-q", "-u", "origin", "main")
    for name in ("agent-one", "agent-two", "agent-three"):
        path = work / ".claude" / "worktrees" / name
        _git(work, "worktree", "add", "-q", "-b", name, str(path))
        (path / f"{name}.txt").write_text(name, encoding="utf-8")
        _git(path, "add", f"{name}.txt")
        _git(path, "commit", "-q", "-m", name)
        past = time.time() - 3600
        os.utime(path / ".git", (past, past))
    return work


class _Remote:
    """Counts the ``ls-remote`` calls the decision module makes, optionally failing them."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, fail_with: int | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        real: Callable[..., Any] = decision_module.run_git

        def counting(repo: Path, *args: str, **kwargs: Any) -> Any:
            if "ls-remote" in args:
                self.calls.append(kwargs)
                if fail_with is not None:
                    return subprocess.CompletedProcess(args, fail_with, "", "unreachable")
            return real(repo, *args, **kwargs)

        monkeypatch.setattr(decision_module, "run_git", counting)


def test_several_worktree_branches_make_one_short_listing(
    clone: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    remote = _Remote(monkeypatch)
    reading = collect_verdicts(clone, _CONFIG, budget_seconds=60.0, process_cwds_fn=_elsewhere)
    assert len(reading.verdicts) == 3
    assert len(remote.calls) == 1
    assert remote.calls[0]["timeout"] <= _SHORT
    assert not reading.remote_unread


@pytest.mark.parametrize("failure", [128, GIT_TIMED_OUT])
def test_an_unreadable_remote_proves_nothing_and_says_so(
    clone: Path, monkeypatch: pytest.MonkeyPatch, failure: int
) -> None:
    remote = _Remote(monkeypatch, fail_with=failure)
    reading = collect_verdicts(clone, _CONFIG, budget_seconds=60.0, process_cwds_fn=_elsewhere)
    assert len(remote.calls) == 1
    assert reading.remote_unread
    assert all(verdict.kind is not VerdictKind.REMOVE for verdict in reading.verdicts)
    lines = worktree_summary_lines(clone, _CONFIG, budget_seconds=60.0, process_cwds_fn=_elsewhere)
    assert any("remote unread" in line for line in lines)
    assert not any("Clear the removable" in line for line in lines)


def test_a_clean_worktree_is_not_removable_while_the_remote_is_unread(
    clone: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clean = clone / ".claude" / "worktrees" / "agent-clean"
    _git(clone, "worktree", "add", "-q", "-b", "agent-clean", str(clean))
    past = time.time() - 3600
    os.utime(clean / ".git", (past, past))
    _Remote(monkeypatch, fail_with=128)
    reading = collect_verdicts(clone, _CONFIG, budget_seconds=60.0, process_cwds_fn=_elsewhere)
    assert all(verdict.kind is not VerdictKind.REMOVE for verdict in reading.verdicts)
