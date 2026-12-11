"""User-facing text must not promise an archive or a restore for scratch that is deleted.

Scratch removal is permanent (Plan 00657): the housekeeping apply step and the
merged-worktree disposal delete, and nothing archives a scratch entry any more.
Text that still promises "archived, restorable" is how data gets lost: a reader
who believes a restore exists does not keep what they need. A seat was misled by
exactly that wording in the housekeeping step list (#649).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.branch_creation import MERGED_WORKTREE_ROUTE
from claude_code_hooks_daemon.daemon.housekeeping import (
    HOUSEKEEPING_STEPS,
    SCRATCH_SWEEP_APPLY_STEP,
)

_REPO = Path(__file__).resolve().parents[2]

# A promise of recovery: "archive"/"archived"/"archives" or "restore"/"restorable".
# "purge-archives" names the one-off command that empties an OLD store, which is
# true and is allowed.
_PROMISE = re.compile(r"(?<!purge-)archiv|restor", re.IGNORECASE)


def _apply_step_purpose() -> str:
    return next(s.purpose for s in HOUSEKEEPING_STEPS if s.name == SCRATCH_SWEEP_APPLY_STEP)


def test_the_apply_step_says_its_deletion_is_permanent() -> None:
    purpose = _apply_step_purpose()
    assert "permanent" in purpose.lower()
    assert not _PROMISE.search(purpose), purpose


def test_the_merged_worktree_route_promises_no_restore() -> None:
    assert not _PROMISE.search(MERGED_WORKTREE_ROUTE), MERGED_WORKTREE_ROUTE


@pytest.mark.parametrize(
    "relative",
    [
        "src/claude_code_hooks_daemon/core/branch_ladder.py",
        "src/claude_code_hooks_daemon/daemon/branch_safety.py",
        "src/claude_code_hooks_daemon/handlers/post_tool_use/cleanup_after_merge.py",
        "CLAUDE/core/Worktree.core.md",
        "src/claude_code_hooks_daemon/install/templates/core/Worktree.core.md",
        "src/claude_code_hooks_daemon/handlers/pre_tool_use/scratch_cap_guard.py",
        "docs/guides/HANDLER_REFERENCE.md",
    ],
)
def test_no_reap_or_sweep_text_says_scratch_is_archived(relative: str) -> None:
    text = (_REPO / relative).read_text(encoding="utf-8")
    stale = re.compile(
        r"archives (its|a merged worktree's) (worktree's )?untracked/scratch"
        r"|archive the scratch|scratch archived first|untracked/scratch/ restorably"
        r"|sweep then archives it",
    )
    assert not stale.search(text), f"{relative}: {stale.search(text)}"
