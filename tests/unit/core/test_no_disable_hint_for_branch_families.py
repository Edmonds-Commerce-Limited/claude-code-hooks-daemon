"""Branch, worktree, merge, stash and scratch guard refusals never name a way to switch them off.

The router appends "To disable: ..." to a deny unless the handler sets
``advertises_disable = False``. These families protect work a session must not lose, so
the hint is omitted; every other guard keeps it.
"""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.core.handler import Handler
from claude_code_hooks_daemon.core.hook_result import Decision, HookResult
from claude_code_hooks_daemon.core.router import inject_config_key_footer
from claude_code_hooks_daemon.handlers.pre_tool_use.ancestry_preserving_merge import (
    AncestryPreservingMergeHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.branch_creation_guard import (
    BranchCreationGuardHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.branch_reject_dispatch_gate import (
    BranchRejectDispatchGateHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler
from claude_code_hooks_daemon.handlers.pre_tool_use.detached_head_commit_guard import (
    DetachedHeadCommitGuardHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.git_stash import GitStashHandler
from claude_code_hooks_daemon.handlers.pre_tool_use.human_approval_check import (
    HumanApprovalCheckHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.merge_to_main_approval import (
    MergeToMainApprovalHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.scratch_cap_guard import (
    ScratchCapGuardHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.scratch_keep_marker_guard import (
    ScratchKeepMarkerGuardHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.scratch_unowned_entry import (
    ScratchUnownedEntryHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.sed_blocker import SedBlockerHandler
from claude_code_hooks_daemon.handlers.pre_tool_use.subagent_worktree_write_guard import (
    SubagentWorktreeWriteGuardHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.worktree_file_copy import (
    WorktreeFileCopyHandler,
)
from claude_code_hooks_daemon.handlers.stop.branch_stop_guard import BranchStopGuardHandler
from claude_code_hooks_daemon.handlers.subagent_stop.branch_subagent_stop_guard import (
    BranchSubagentStopGuardHandler,
)
from claude_code_hooks_daemon.handlers.worktree_create.worktree_create_handler import (
    WorktreeCreateHandler,
)

_FAMILIES: list[type[Handler]] = [
    AncestryPreservingMergeHandler,
    BranchCreationGuardHandler,
    BranchRejectDispatchGateHandler,
    BranchStopGuardHandler,
    BranchSubagentStopGuardHandler,
    DestructiveGitHandler,
    DetachedHeadCommitGuardHandler,
    GitStashHandler,
    HumanApprovalCheckHandler,
    MergeToMainApprovalHandler,
    ScratchCapGuardHandler,
    ScratchKeepMarkerGuardHandler,
    ScratchUnownedEntryHandler,
    SubagentWorktreeWriteGuardHandler,
    WorktreeCreateHandler,
    WorktreeFileCopyHandler,
]


@pytest.mark.parametrize("handler_class", _FAMILIES, ids=lambda c: c.__name__)
def test_the_family_omits_the_disable_hint(handler_class: type[Handler]) -> None:
    assert handler_class.advertises_disable is False


def test_the_router_adds_no_footer_for_a_family_handler() -> None:
    result = HookResult(decision=Decision.DENY, reason="refused")
    inject_config_key_footer(result, "pre_tool_use", GitStashHandler())
    assert result.reason == "refused"
    assert "To disable" not in (result.reason or "")


def test_other_guards_keep_the_disable_hint() -> None:
    result = HookResult(decision=Decision.DENY, reason="refused")
    inject_config_key_footer(result, "pre_tool_use", SedBlockerHandler())
    assert "To disable: handlers.pre_tool_use." in (result.reason or "")
