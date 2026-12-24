"""A fresh session's first scratch writes pass the default guard (Plan 00665, the reviewer's red).

The guard refuses strays by default, so it can only ship together with a SessionStart that makes
the TTL layout. This drives the real handlers in order, under the default config: SessionStart
makes the session directory, a Write lands inside it, and a Bash command makes a new stamped entry.
None of them is refused or advised. The same holds from a linked worktree, whose writes go to the
main checkout's scratch.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.handlers.pre_tool_use.scratch_unowned_entry import (
    ScratchUnownedEntryHandler,
)
from claude_code_hooks_daemon.handlers.session_start.scratch_sweep import ScratchSweepHandler

_SID = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
_GIT = ["git", "-c", "user.email=t@example.com", "-c", "user.name=t"]


def _repo(tmp_path: Path) -> Path:
    main = tmp_path / "main"
    subprocess.run([*_GIT, "init", "-q", str(main)], check=True)
    subprocess.run([*_GIT, "-C", str(main), "commit", "-q", "--allow-empty", "-m", "r"], check=True)
    return main


def _start(checkout: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Run the real SessionStart handler in ``checkout``; return the session directory it named."""
    handler = ScratchSweepHandler()
    monkeypatch.setattr(handler, "_get_project_root", lambda: checkout)
    result = handler.handle(
        {
            "hook_event_name": "SessionStart",
            "session_id": _SID,
            "source": "startup",
            "cwd": str(checkout),
        }
    )
    named = [line for line in result.context if "Your scratch directory: " in line]
    assert len(named) == 1, result.context
    return Path(named[0].split("Your scratch directory: ", 1)[1].strip())


def _guard(session: Path) -> ScratchUnownedEntryHandler:
    """The default guard, its clock at the session directory's own stamp (never across midnight)."""
    guard = ScratchUnownedEntryHandler()
    stamp = float(session.name.split("-", 1)[0])
    guard._now = lambda: stamp
    return guard


def _event(tool: str, tool_input: dict[str, str], cwd: Path) -> dict[str, Any]:
    return {"tool_name": tool, "tool_input": tool_input, "session_id": _SID, "cwd": str(cwd)}


def _flow(checkout: Path, main: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    session = _start(checkout, monkeypatch)
    assert session.parent == main / "untracked" / "scratch" / "ttl-24h"
    assert session.is_dir()
    guard = _guard(session)

    write = _event("Write", {"file_path": str(session / "notes.md"), "content": "x"}, checkout)
    assert not guard.matches(write)

    entry = main / "untracked" / "scratch" / "ttl-60m" / f"{session.name.split('-', 1)[0]}-probe"
    bash = _event("Bash", {"command": f'mkdir -p "{entry}" && echo hi > "{entry}/a.txt"'}, checkout)
    assert not guard.matches(bash)


def test_in_the_main_checkout_the_first_writes_pass_the_default_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    main = _repo(tmp_path)
    _flow(main, main, monkeypatch)


def test_in_a_linked_worktree_the_first_writes_go_to_the_main_scratch_and_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    main = _repo(tmp_path)
    linked = tmp_path / "linked"
    subprocess.run(
        [*_GIT, "-C", str(main), "worktree", "add", "-q", "-b", "side", str(linked)], check=True
    )
    _flow(linked, main, monkeypatch)
    assert not (linked / "untracked" / "scratch").exists()
