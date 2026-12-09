"""git_upstream_checker's mode default in single-branch mode (Plan 00654 Task 3.2)."""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig, BranchMode
from claude_code_hooks_daemon.handlers.session_start.git_upstream_checker import (
    GitUpstreamCheckerHandler,
)


def _handler(branch_mode: BranchMode, mode: str | None = None) -> GitUpstreamCheckerHandler:
    handler = GitUpstreamCheckerHandler()
    handler._branches = BranchesConfig(mode=branch_mode)
    if mode is not None:
        handler._mode = mode
    return handler


@pytest.mark.parametrize(
    ("branch_mode", "expected"), [("single-branch", "auto-pull"), ("feature-branch", "warn")]
)
def test_unset_mode_defaults_by_branch_mode(branch_mode: BranchMode, expected: str) -> None:
    assert _handler(branch_mode)._resolve_mode() == expected


@pytest.mark.parametrize("mode", ["warn", "agent-pull"])
def test_a_set_mode_wins_in_single_branch_mode(mode: str) -> None:
    assert _handler("single-branch", mode)._resolve_mode() == mode


def test_an_unknown_mode_falls_back_to_the_branch_mode_default() -> None:
    assert _handler("single-branch", "nonsense")._resolve_mode() == "auto-pull"


def test_claude_md_states_the_single_branch_default() -> None:
    text = GitUpstreamCheckerHandler().get_claude_md() or ""
    assert "single-branch" in text
