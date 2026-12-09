"""Each handler that changes in single-branch mode says so in its guidance (Plan 00654 Task 4.1)."""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.core import Handler
from claude_code_hooks_daemon.handlers.pre_tool_use.branch_creation_guard import (
    BranchCreationGuardHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.human_approval_check import (
    HumanApprovalCheckHandler,
)
from claude_code_hooks_daemon.handlers.session_start.branch_sweep import BranchSweepHandler
from claude_code_hooks_daemon.handlers.session_start.git_upstream_checker import (
    GitUpstreamCheckerHandler,
)
from claude_code_hooks_daemon.handlers.stop.branch_stop_guard import BranchStopGuardHandler
from claude_code_hooks_daemon.handlers.worktree_create.worktree_create_handler import (
    WorktreeCreateHandler,
)


@pytest.mark.parametrize(
    "handler_type",
    [
        BranchCreationGuardHandler,
        HumanApprovalCheckHandler,
        BranchSweepHandler,
        GitUpstreamCheckerHandler,
        BranchStopGuardHandler,
        WorktreeCreateHandler,
    ],
)
def test_guidance_names_single_branch_mode(handler_type: type[Handler]) -> None:
    text = handler_type().get_claude_md() or ""
    assert "branches.mode: single-branch" in text
