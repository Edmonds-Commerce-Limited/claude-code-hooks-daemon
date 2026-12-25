"""The branch_sweep handler reads the MERGED removal ledger (#846).

Where a project tracks its removal ledger, the daemon appends to an untracked side-file.
The handler's SessionStart digest count must therefore cover the tracked records AND the
pending side-file ones, a record in both counted once; the core-level merge is tested in
``tests/unit/core/test_branch_removal_ledger_side_file.py``, this pins the handler itself.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from tests.unit.core.test_branch_removal_ledger_side_file import (
    LEDGER,
    _line,
    _track_ledger,
    repo,
)

from claude_code_hooks_daemon.constants import HookInputField
from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.branch_inventory import BranchInventoryError
from claude_code_hooks_daemon.core.branch_reject import append_ledger, ledger_side_file
from claude_code_hooks_daemon.handlers.session_start.branch_sweep import BranchSweepHandler

_ = repo

_ROOT = "claude_code_hooks_daemon.handlers.session_start.branch_sweep.ProjectContext.project_root"
_BUILD = "claude_code_hooks_daemon.handlers.session_start.branch_sweep.build_inventory"


def _context(repo: Path, tmp_path: Path) -> str:
    handler = BranchSweepHandler()
    handler._untracked_override = tmp_path / "daemon-untracked"
    payload = {HookInputField.HOOK_EVENT_NAME: "SessionStart", "source": "startup"}
    with (
        patch(_BUILD, side_effect=BranchInventoryError("no inventory")),
        patch(_ROOT, return_value=repo),
    ):
        result = handler.handle(payload)
    assert result.decision == Decision.ALLOW
    return "\n".join(result.context)


def test_the_handler_counts_the_tracked_record_and_the_pending_side_file_record(
    repo: Path, tmp_path: Path
) -> None:
    ledger = _track_ledger(repo)
    append_ledger(ledger, _line("removed-now"))
    side = ledger_side_file(ledger)
    assert side is not None and side.exists()
    text = _context(repo, tmp_path)
    assert "2 removal(s)" in text
    assert "branch-removals.pending.jsonl" in text
    assert "branch-reject fold" in text


def test_a_record_in_both_files_is_counted_once_by_the_handler(repo: Path, tmp_path: Path) -> None:
    ledger = _track_ledger(repo)
    append_ledger(ledger, _line("removed-now"))
    side = ledger_side_file(ledger)
    assert side is not None
    with ledger.open("a", encoding="utf-8") as handle:
        handle.write(side.read_text(encoding="utf-8"))
    assert "2 removal(s)" in _context(repo, tmp_path)
    assert (repo / LEDGER).exists()
