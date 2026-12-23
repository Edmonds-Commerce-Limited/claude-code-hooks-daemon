"""scratch_unowned_entry names a route that works from a linked worktree (#1007).

The daemon's `bin/` is gitignored, so it does not exist inside a linked worktree,
and the project-root-relative wrapper the fix line named failed there. Run from
the main checkout instead, `scratch new` made the entry in the MAIN checkout's
scratch, which a worktree-bound sub-agent may not write (#328). The line names
the wrapper by its absolute path. Under scratch by declared time limit (Plan
00665) there is one scratch, the main tree's, so a new entry in a linked
worktree's own scratch is refused naming the main path that `scratch new` uses.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import ScratchConfig, ScratchSweepConfig
from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import scratch_unowned_entry
from claude_code_hooks_daemon.handlers.pre_tool_use.scratch_unowned_entry import (
    ScratchUnownedEntryHandler,
)

_ABSOLUTE = "/abs/project/bin/hooks-daemon"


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
    (root / "README").write_text("x\n")
    _git(root, "add", "README")
    _git(root, "commit", "-q", "-m", "init")
    (root / "untracked" / "scratch").mkdir(parents=True)
    return root.resolve()


@pytest.fixture
def worktree(repo: Path) -> Path:
    where = repo / "untracked" / "worktrees" / "wt1"
    where.parent.mkdir(parents=True)
    _git(repo, "worktree", "add", "-q", "-b", "wt1", str(where))
    (where / "untracked" / "scratch").mkdir(parents=True)
    return where.resolve()


@pytest.fixture(autouse=True)
def absolute_wrapper(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        scratch_unowned_entry,
        "daemon_cli_command",
        lambda *args: " ".join((_ABSOLUTE, *args)),
    )


def _blocking() -> ScratchUnownedEntryHandler:
    handler = ScratchUnownedEntryHandler()
    handler._scratch = ScratchConfig(sweep=ScratchSweepConfig(unowned_entry="block"))
    return handler


def _write(path: Path, cwd: Path) -> dict[str, Any]:
    return {
        "tool_name": "Write",
        "tool_input": {"file_path": str(path), "content": "x"},
        "cwd": str(cwd),
    }


def test_the_fix_line_names_the_wrapper_by_its_absolute_path(repo: Path) -> None:
    result = _blocking().handle(_write(repo / "untracked" / "scratch" / "x.txt", repo))
    assert result.decision == Decision.DENY
    assert f"`{_ABSOLUTE} scratch new <name>" in (result.reason or "")


def test_in_a_linked_worktree_it_names_the_main_scratch_and_the_absolute_wrapper(
    repo: Path, worktree: Path
) -> None:
    result = _blocking().handle(_write(worktree / "untracked" / "scratch" / "x.txt", worktree))
    assert result.decision == Decision.DENY
    assert f"`{_ABSOLUTE} scratch new <name>" in (result.reason or "")
    assert str(repo / "untracked" / "scratch") in (result.reason or "")


def test_the_worktree_is_found_from_the_entry_not_the_cwd(repo: Path, worktree: Path) -> None:
    result = _blocking().handle(_write(worktree / "untracked" / "scratch" / "x.txt", repo))
    assert result.decision == Decision.DENY
    assert "this worktree's own scratch" in (result.reason or "")


def test_the_main_checkout_gets_no_worktree_sentence(repo: Path, worktree: Path) -> None:
    result = _blocking().handle(_write(repo / "untracked" / "scratch" / "x.txt", worktree))
    assert "worktree's own scratch" not in (result.reason or "")


def test_the_advisory_carries_the_same_route(repo: Path, worktree: Path) -> None:
    handler = ScratchUnownedEntryHandler()
    handler._scratch = ScratchConfig(sweep=ScratchSweepConfig(unowned_entry="advise"))
    result = handler.handle(_write(worktree / "untracked" / "scratch" / "x.txt", worktree))
    assert result.decision == Decision.ALLOW
    text = "\n".join(result.context)
    assert f"`{_ABSOLUTE} scratch new <name>" in text
    assert str(repo / "untracked" / "scratch") in text
