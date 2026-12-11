"""``branches.mode``: the repository's branch workflow (Plan 00654 Task 1.1).

``feature-branch`` is today's behaviour and stays the default. ``single-branch``
states that commits go straight to the default branch, so a config that also
asks a human to approve every merge into it contradicts itself.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from claude_code_hooks_daemon.config.models import (
    BRANCH_MODE_FEATURE,
    BRANCH_MODE_SINGLE,
    BranchesConfig,
    Config,
)


class TestMode:
    def test_default_is_feature_branch(self) -> None:
        assert BranchesConfig().mode == BRANCH_MODE_FEATURE == "feature-branch"

    def test_single_branch_is_accepted(self) -> None:
        config = BranchesConfig.model_validate({"mode": "single-branch"})
        assert config.mode == BRANCH_MODE_SINGLE == "single-branch"
        assert config.single_branch is True

    def test_feature_branch_is_not_single_branch(self) -> None:
        assert BranchesConfig().single_branch is False

    @pytest.mark.parametrize("value", ["single", "trunk", "", "Single-Branch"])
    def test_other_values_are_rejected(self, value: str) -> None:
        with pytest.raises(ValidationError, match="mode"):
            BranchesConfig.model_validate({"mode": value})


class TestEphemeralTtl:
    def test_default_is_24_hours(self) -> None:
        assert BranchesConfig().ephemeral_ttl_hours == 24

    def test_a_positive_value_is_accepted(self) -> None:
        assert BranchesConfig.model_validate({"ephemeral_ttl_hours": 6}).ephemeral_ttl_hours == 6

    @pytest.mark.parametrize("value", [0, -1])
    def test_below_one_is_rejected(self, value: int) -> None:
        with pytest.raises(ValidationError, match="ephemeral_ttl_hours"):
            BranchesConfig.model_validate({"ephemeral_ttl_hours": value})


class TestMergeApprovalContradiction:
    def test_single_branch_with_merge_approval_is_a_load_error(self) -> None:
        with pytest.raises(ValidationError, match="merge_to_main_requires_human_approval"):
            Config.model_validate(
                {
                    "branches": {"mode": "single-branch"},
                    "worktree": {"merge_to_main_requires_human_approval": True},
                }
            )

    def test_single_branch_without_merge_approval_loads(self) -> None:
        config = Config.model_validate({"branches": {"mode": "single-branch"}})
        assert config.branches.single_branch is True

    def test_feature_branch_with_merge_approval_loads(self) -> None:
        config = Config.model_validate(
            {"worktree": {"merge_to_main_requires_human_approval": True}}
        )
        assert config.worktree.merge_to_main_requires_human_approval is True


class TestShippedExample:
    def test_the_single_branch_example_config_loads_in_single_branch_mode(self) -> None:
        example = Path(__file__).parents[3] / "examples" / "single_branch" / "hooks-daemon.yaml"
        config = Config.model_validate(yaml.safe_load(example.read_text(encoding="utf-8")))
        assert config.branches.single_branch is True
