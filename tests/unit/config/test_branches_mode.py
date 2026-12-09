"""`branches.mode` and `branches.ephemeral_ttl_hours` (Plan 00654 Task 1.1)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from claude_code_hooks_daemon.config.models import (
    BRANCH_MODE_FEATURE,
    BRANCH_MODE_SINGLE,
    BranchesConfig,
    Config,
)


class TestBranchesMode:
    def test_default_is_feature_branch(self) -> None:
        config = BranchesConfig()
        assert config.mode == BRANCH_MODE_FEATURE == "feature-branch"
        assert config.is_single_branch is False

    def test_single_branch_is_accepted(self) -> None:
        config = BranchesConfig(mode="single-branch")
        assert config.mode == BRANCH_MODE_SINGLE
        assert config.is_single_branch is True

    def test_unknown_mode_is_refused(self) -> None:
        with pytest.raises(ValidationError):
            BranchesConfig(mode="trunk")

    def test_ephemeral_ttl_default(self) -> None:
        assert BranchesConfig().ephemeral_ttl_hours == 24

    def test_ephemeral_ttl_must_be_positive(self) -> None:
        with pytest.raises(ValidationError):
            BranchesConfig(ephemeral_ttl_hours=0)


class TestMergeApprovalContradiction:
    def test_single_branch_with_merge_approval_is_refused(self) -> None:
        with pytest.raises(ValidationError, match="single-branch"):
            Config.model_validate(
                {
                    "branches": {"mode": "single-branch"},
                    "worktree": {"merge_to_main_requires_human_approval": True},
                }
            )

    def test_single_branch_alone_loads(self) -> None:
        config = Config.model_validate({"branches": {"mode": "single-branch"}})
        assert config.branches.is_single_branch is True

    def test_feature_branch_with_merge_approval_loads(self) -> None:
        config = Config.model_validate(
            {"worktree": {"merge_to_main_requires_human_approval": True}}
        )
        assert config.worktree.merge_to_main_requires_human_approval is True
