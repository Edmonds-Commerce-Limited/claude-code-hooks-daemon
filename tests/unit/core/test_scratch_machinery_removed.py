"""The old scratch machinery is gone (Plan 00665, DESIGN-scratch-ttl.md section 7).

Scratch is removed by its declared time limit, so the judge, hold, archive, retire and cap code has no
reader. Each module below is deleted whole; the pieces that survived a split live in their new homes.
"""

from __future__ import annotations

import importlib
import importlib.util

import pytest

REMOVED_MODULES = (
    "merged_worktree_disposal",
    "scratch_apply",
    "scratch_deletion",
    "scratch_session",
    "scratch_verdict_types",
    "scratch_verdict",
    "scratch_sweep",
    "scratch_hold_store",
    "scratch_inventory",
    "scratch_caps",
    "scratch_repos",
    "scratch_retire",
    "scratch_worktree_dispose",
    "scratch_worktree_manifest",
    "scratch_archive",
    "scratch_archive_pack",
    "scratch_archive_restore",
    "scratch_archive_expire",
    "scratch_archive_status",
    "scratch_archive_purge",
    "scratch_archive_claim",
    "scratch_archive_remove",
    "scratch_clock",
    "scratch_store_view",
    "scratch_hold",
    "scratch_own_plain",
    "scratch_pointer_records",
    "scratch_references",
    "scratch_filing",
    "scratch_walk_cursor",
    "scratch_progress",
    "scratch_fs_ops",
)

REMOVED_HANDLER_MODULES = (
    "handlers.pre_tool_use.scratch_cap_guard",
    "handlers.pre_tool_use.scratch_keep_marker_guard",
    "handlers.post_tool_use.scratch_inventory_refresher",
)


@pytest.mark.parametrize("name", REMOVED_MODULES)
def test_a_removed_core_module_no_longer_exists(name: str) -> None:
    assert importlib.util.find_spec(f"claude_code_hooks_daemon.core.{name}") is None


@pytest.mark.parametrize("name", REMOVED_HANDLER_MODULES)
def test_a_removed_handler_module_no_longer_exists(name: str) -> None:
    assert importlib.util.find_spec(f"claude_code_hooks_daemon.{name}") is None


def test_the_surviving_pieces_of_the_splits_have_their_new_homes() -> None:
    events = importlib.import_module("claude_code_hooks_daemon.core.disposal_events")
    assert events.EVENTS_FILE_NAME == "scratch-disposal-events.jsonl"
    assert callable(events.append_event)
    ttl = importlib.import_module("claude_code_hooks_daemon.core.scratch_ttl")
    assert issubclass(ttl.SessionError, Exception)
    assert ttl.check_session_id("abcdef12-xyz") == "abcdef12"


def test_the_removed_handlers_have_no_id_priority_or_rule() -> None:
    from claude_code_hooks_daemon.constants import HandlerID, Priority
    from claude_code_hooks_daemon.constants.rule_ids import RuleID

    for name in ("SCRATCH_CAP_GUARD", "SCRATCH_KEEP_MARKER_GUARD", "SCRATCH_INVENTORY_REFRESHER"):
        assert not hasattr(HandlerID, name)
        assert not hasattr(Priority, name)
    assert not hasattr(RuleID, "SCRATCH_CAP")
    assert not hasattr(RuleID, "SCRATCH_KEEP_MARKER")
    assert RuleID.SCRATCH_UNOWNED_ENTRY == "R-SCRATCH-UNOWNED-ENTRY"
