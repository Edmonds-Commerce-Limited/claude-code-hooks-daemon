"""The branch pool ladder is silent in single-branch mode (Plan 00654 Task 3.2)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.support.ladder_repo import add_open_branches, init_repo

from claude_code_hooks_daemon.config.models import BranchesConfig, BranchMode, BranchWipConfig
from claude_code_hooks_daemon.core.branch_ladder import LadderThrottle, PressureCache, ladder_notice
from claude_code_hooks_daemon.handlers.pre_tool_use.branch_pool_pressure_advisor import (
    BranchPoolPressureAdvisorHandler,
)
from claude_code_hooks_daemon.handlers.user_prompt_submit.branch_pool_pressure_prompt import (
    BranchPoolPressurePromptHandler,
)

TOOL: dict[str, Any] = {"session_id": "s1", "tool_name": "Read", "tool_input": {"file_path": "/x"}}


def _config(mode: BranchMode) -> BranchesConfig:
    return BranchesConfig(
        mode=mode, wip=BranchWipConfig(cap=10, creation_grace=2, count_remote=False)
    )


@pytest.fixture
def full_repo(tmp_path: Path) -> Path:
    root = init_repo(tmp_path)
    add_open_branches(root, 11)
    return root


@pytest.mark.parametrize(
    "handler_type", [BranchPoolPressureAdvisorHandler, BranchPoolPressurePromptHandler]
)
@pytest.mark.parametrize(("mode", "expected"), [("single-branch", False), ("feature-branch", True)])
def test_the_ladder_speaks_only_in_feature_branch_mode(
    full_repo: Path,
    handler_type: type[BranchPoolPressureAdvisorHandler] | type[BranchPoolPressurePromptHandler],
    mode: BranchMode,
    expected: bool,
) -> None:
    handler = handler_type()
    handler._branches = _config(mode)
    handler._project_root_override = full_repo
    handler._throttle = LadderThrottle()
    handler._cache = PressureCache(ttl=0.0)
    assert handler.matches(TOOL) is expected


def test_ladder_notice_is_empty_in_single_branch_mode(full_repo: Path) -> None:
    lines = ladder_notice(full_repo, _config("single-branch"), session_id=None, throttle=None)
    assert lines == []
