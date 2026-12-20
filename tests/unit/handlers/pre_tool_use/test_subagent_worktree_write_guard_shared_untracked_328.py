"""A worktree sub-agent may write the main checkout's scratch and agent reports (#328).

`untracked/scratch/` and `untracked/agent-reports/` in the main checkout hold no
branch's work: they are gitignored, and they are where the scratch rules, the
journal scaffolder and coordinators' briefs send short-lived files. A write there
cannot land on another branch, so it is not a crossing. Every other path in the
main checkout, its ignored ones included, still is, and so is a linked worktree
that happens to sit under the scratch directory.

Real repositories and real `git worktree add`, as in the guard's main test file.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.handlers.pre_tool_use.subagent_worktree_write_guard import (
    SubagentWorktreeWriteGuardHandler,
)


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.email=t@example.com", "-c", "user.name=t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "main"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    (root / "src").mkdir()
    (root / "src" / "mod.py").write_text("x = 1\n")
    (root / ".gitignore").write_text("untracked/\n")
    _git(root, "add", "src/mod.py", ".gitignore")
    _git(root, "commit", "-q", "-m", "init")
    (root / "untracked" / "scratch" / "s-20261220T000000Z-abcd1234").mkdir(parents=True)
    (root / "untracked" / "agent-reports").mkdir(parents=True)
    (root / "untracked" / "venv").mkdir(parents=True)
    return root.resolve()


def _worktree(repo: Path, where: Path, branch: str) -> Path:
    where.parent.mkdir(parents=True, exist_ok=True)
    _git(repo, "worktree", "add", "-q", "-b", branch, str(where))
    return where.resolve()


@pytest.fixture
def wt_a(repo: Path) -> Path:
    return _worktree(repo, repo / "untracked" / "worktrees" / "a", "a")


def _event(target: Path | str, cwd: Path | str, agent: str = "agent-1") -> dict[str, Any]:
    return {
        "hook_event_name": "PreToolUse",
        "tool_name": "Write",
        "tool_input": {"file_path": str(target)},
        "cwd": str(cwd),
        "agent_id": agent,
    }


@pytest.fixture
def handler() -> SubagentWorktreeWriteGuardHandler:
    return SubagentWorktreeWriteGuardHandler()


SESSION = "untracked/scratch/s-20261220T000000Z-abcd1234"


@pytest.mark.parametrize(
    "relative",
    [
        f"{SESSION}/commit-msg.txt",
        f"{SESSION}/nested/deeper/out.txt",
        "untracked/scratch/loose.txt",
        "untracked/agent-reports/261220-python-developer-opus.md",
    ],
)
def test_the_main_checkouts_scratch_and_reports_are_not_a_crossing(
    handler: SubagentWorktreeWriteGuardHandler, repo: Path, wt_a: Path, relative: str
) -> None:
    assert not handler.matches(_event(repo / relative, wt_a))


def test_a_bound_agent_may_write_the_main_scratch_from_any_cwd(
    handler: SubagentWorktreeWriteGuardHandler, repo: Path, wt_a: Path
) -> None:
    assert not handler.matches(_event(wt_a / "src" / "new.py", wt_a))
    assert not handler.matches(_event(repo / SESSION / "body.md", repo))


@pytest.mark.parametrize(
    "relative",
    [
        "src/mod.py",
        "untracked/venv/bin/python",
        "untracked/notes.txt",
        ".gitignore",
        f"{SESSION}/../../../src/mod.py",
    ],
)
def test_every_other_main_checkout_path_is_still_a_crossing(
    handler: SubagentWorktreeWriteGuardHandler, repo: Path, wt_a: Path, relative: str
) -> None:
    assert handler.matches(_event(repo / relative, wt_a))


def test_a_symlink_in_scratch_into_the_main_tree_is_still_a_crossing(
    handler: SubagentWorktreeWriteGuardHandler, repo: Path, wt_a: Path
) -> None:
    (repo / SESSION / "src-link").symlink_to(repo / "src")
    assert handler.matches(_event(repo / SESSION / "src-link" / "mod.py", wt_a))


def test_a_worktree_under_the_scratch_directory_is_still_a_crossing(
    handler: SubagentWorktreeWriteGuardHandler, repo: Path, wt_a: Path
) -> None:
    sibling = _worktree(repo, repo / SESSION / "probe-wt", "probe")
    assert handler.matches(_event(sibling / "src" / "mod.py", wt_a))


def test_a_linked_worktrees_own_scratch_is_its_own(
    handler: SubagentWorktreeWriteGuardHandler, repo: Path, wt_a: Path
) -> None:
    sibling = _worktree(repo, repo / "untracked" / "worktrees" / "b", "b")
    assert handler.matches(_event(sibling / "untracked" / "scratch" / "x.txt", wt_a))


def test_a_write_to_the_main_scratch_binds_nothing(
    handler: SubagentWorktreeWriteGuardHandler, repo: Path, wt_a: Path
) -> None:
    assert not handler.matches(_event(repo / SESSION / "first.txt", repo))
    assert handler.binding_count() == 0
