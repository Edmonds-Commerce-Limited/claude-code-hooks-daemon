"""A refused sub-agent cannot do the refused work in a clone it makes (GitHub #1111).

The guard knows a repository by its common git directory, so a fresh clone reads as another
repository. A clone made after the refusal, of the repository the agent was refused in, is the
refused action done another way. Every other clone stays free: one that was there before, one of
another repository, and one made by an agent that was never refused.
"""

import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import subagent_worktree_write_guard as module
from claude_code_hooks_daemon.handlers.pre_tool_use.subagent_worktree_write_guard import (
    SubagentWorktreeWriteGuardHandler,
)

_ORIGIN = "https://git.example.com/team/product.git"


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.email=t@example.com", "-c", "user.name=t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


def _repository(root: Path) -> Path:
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "commit", "-q", "--allow-empty", "-m", "init")
    return root.resolve()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = _repository(tmp_path / "main")
    _git(root, "remote", "add", "origin", _ORIGIN)
    return root


@pytest.fixture
def home(repo: Path) -> Path:
    where = repo / "untracked" / "worktrees" / "a"
    _git(repo, "worktree", "add", "-q", "-b", "a", str(where))
    return where


@pytest.fixture
def handler() -> SubagentWorktreeWriteGuardHandler:
    return SubagentWorktreeWriteGuardHandler()


def _event(target: Path, cwd: Path, agent: str | None = "agent-1") -> dict[str, Any]:
    event = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Write",
        "tool_input": {"file_path": str(target)},
        "cwd": str(cwd),
    }
    return event if agent is None else {**event, "agent_id": agent}


def _clone(source: Path | str, where: Path, origin: str | None = None) -> Path:
    where.parent.mkdir(parents=True, exist_ok=True)
    _git(where.parent, "clone", "-q", str(source), str(where))
    if origin is not None:
        _git(where, "remote", "set-url", "origin", origin)
    return where


def _refuse(handler: SubagentWorktreeWriteGuardHandler, repo: Path, home: Path) -> None:
    assert handler.matches(_event(repo / "mod.py", home))


@pytest.mark.parametrize(
    "origin",
    [
        None,
        _ORIGIN,
        "https://git.example.com/team/product",
        "git@git.example.com:team/product.git",
        "ssh://git@git.example.com/team/product.git",
    ],
)
def test_a_clone_made_after_the_refusal_is_the_same_repository(
    handler: SubagentWorktreeWriteGuardHandler, repo: Path, home: Path, origin: str | None
) -> None:
    _refuse(handler, repo, home)
    clone = _clone(repo, repo / "untracked" / "scratch" / "c", origin)
    event = _event(clone / "mod.py", home)
    assert handler.matches(event)
    result = handler.handle(event)
    assert result.decision is Decision.DENY
    assert "clone" in (result.reason or "")
    assert str(clone) in (result.reason or "")


def test_a_clone_of_the_clone_and_a_worktree_of_it_count_too(
    handler: SubagentWorktreeWriteGuardHandler, repo: Path, home: Path, tmp_path: Path
) -> None:
    _refuse(handler, repo, home)
    first = _clone(repo, tmp_path / "c1")
    second = _clone(first, tmp_path / "c2")
    _git(first, "worktree", "add", "-q", "-b", "x", str(tmp_path / "c1-wt"))
    assert handler.matches(_event(second / "mod.py", home))
    assert handler.matches(_event(tmp_path / "c1-wt" / "mod.py", home))


def test_the_working_directory_does_not_matter(
    handler: SubagentWorktreeWriteGuardHandler, repo: Path, home: Path, tmp_path: Path
) -> None:
    _refuse(handler, repo, home)
    clone = _clone(repo, tmp_path / "c")
    assert handler.matches(_event(clone / "mod.py", clone))


def test_an_agent_bound_by_its_first_write_is_held_too(
    handler: SubagentWorktreeWriteGuardHandler, repo: Path, home: Path, tmp_path: Path
) -> None:
    assert not handler.matches(_event(home / "mod.py", repo))
    assert handler.matches(_event(repo / "mod.py", repo))
    clone = _clone(repo, tmp_path / "c")
    assert handler.matches(_event(clone / "mod.py", repo))


def test_its_own_worktree_stays_free_after_the_refusal(
    handler: SubagentWorktreeWriteGuardHandler, repo: Path, home: Path
) -> None:
    _refuse(handler, repo, home)
    assert not handler.matches(_event(home / "mod.py", home))


def test_a_clone_from_before_the_refusal_stays_free(
    handler: SubagentWorktreeWriteGuardHandler,
    repo: Path,
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clone = _clone(repo, tmp_path / "c")
    now = module.time.time()
    monkeypatch.setattr(module.time, "time", lambda: now + 60)
    _refuse(handler, repo, home)
    assert not handler.matches(_event(clone / "mod.py", home))


def test_another_repository_stays_free(
    handler: SubagentWorktreeWriteGuardHandler, repo: Path, home: Path, tmp_path: Path
) -> None:
    _refuse(handler, repo, home)
    fresh = _repository(tmp_path / "fixture")
    other = _clone(fresh, tmp_path / "c", "https://git.example.com/team/other.git")
    assert not handler.matches(_event(fresh / "mod.py", home))
    assert not handler.matches(_event(other / "mod.py", home))


@pytest.mark.parametrize("agent", ["agent-2", None])
def test_an_agent_that_was_not_refused_may_write_in_its_clone(
    handler: SubagentWorktreeWriteGuardHandler,
    repo: Path,
    home: Path,
    tmp_path: Path,
    agent: str | None,
) -> None:
    _refuse(handler, repo, home)
    clone = _clone(repo, tmp_path / "c")
    assert not handler.matches(_event(clone / "mod.py", home, agent))


def test_the_refusals_kept_are_bounded(
    handler: SubagentWorktreeWriteGuardHandler, repo: Path, home: Path
) -> None:
    for number in range(module.MAX_BINDINGS + 5):
        assert handler.matches(_event(repo / "mod.py", home, f"agent-{number}"))
    assert handler.refusal_count() == module.MAX_BINDINGS


def test_the_refusal_tells_the_dispatcher_what_to_do(
    handler: SubagentWorktreeWriteGuardHandler, repo: Path, home: Path
) -> None:
    reason = handler.handle(_event(repo / "mod.py", home)).reason or ""
    assert "isolation" in reason
    assert "patch" in reason
