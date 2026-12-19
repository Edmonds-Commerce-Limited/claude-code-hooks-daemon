"""``_ForceRemovalJudge._head_saved`` fails closed: an unreadable remote is _Unverifiable.

The docstring used to say False for anything unread, but an unlistable tracking-ref set
raises ``_Unverifiable`` out of ``_head_saved`` (the caller turns it into a deny). That
raise IS the fail-closed path, so the docstring says so and this pins it.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.handlers.pre_tool_use import destructive_git
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import (
    _ForceRemovalJudge,
    _HeldTip,
    _Unverifiable,
)

_MODULE = "claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git"


def _held(directory: Path) -> _HeldTip:
    return _HeldTip(
        label="worktree HEAD",
        rule_id=RuleID.GIT_WORKTREE_REMOVE_FORCE,
        directory=directory,
        tip="a" * 40,
        advice="tag it",
    )


def test_an_unlistable_tracking_ref_set_raises_unverifiable(tmp_path: Path) -> None:
    judge = _ForceRemovalJudge(tmp_path, BranchesConfig())
    with (
        patch(f"{_MODULE}.landing_targets", return_value=["origin/main"]),
        patch(f"{_MODULE}.stale_tracking_refs", return_value="remote unreadable"),
        pytest.raises(_Unverifiable, match="could not be read"),
    ):
        judge._head_saved(_held(tmp_path))


def test_the_docstring_names_the_raise() -> None:
    doc = _ForceRemovalJudge._head_saved.__doc__ or ""
    assert "_Unverifiable" in doc
    assert destructive_git._Unverifiable is _Unverifiable
