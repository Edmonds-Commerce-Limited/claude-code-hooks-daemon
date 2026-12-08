"""``plan_workflow.storage`` (Plan 00649): tree by default, hybrid opt-in."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from claude_code_hooks_daemon.config.models import PlanWorkflowConfig


class TestStorageDefaults:
    def test_storage_defaults_to_tree(self) -> None:
        assert PlanWorkflowConfig().storage == "tree"

    def test_meta_branch_defaults_to_plans(self) -> None:
        assert PlanWorkflowConfig().meta_branch == "plans"

    def test_meta_worktree_defaults_to_untracked_plan_meta(self) -> None:
        assert PlanWorkflowConfig().meta_worktree == "untracked/plan-meta"


class TestStorageValidation:
    @pytest.mark.parametrize("value", ["tree", "hybrid", "meta_branch"])
    def test_accepts_known_storage(self, value: str) -> None:
        config = PlanWorkflowConfig.model_validate({"storage": value})
        assert config.storage == value

    def test_rejects_unknown_storage(self) -> None:
        with pytest.raises(ValidationError):
            PlanWorkflowConfig.model_validate({"storage": "elsewhere"})

    def test_meta_worktree_must_be_repo_relative(self) -> None:
        with pytest.raises(ValidationError):
            PlanWorkflowConfig.model_validate({"meta_worktree": "/abs/path"})

    @pytest.mark.parametrize(
        "value",
        [".", "src", "./", "untracked", "untracked/", "untracked/../src", "CLAUDE/plan-meta"],
    )
    def test_meta_worktree_must_be_subdirectory_of_untracked(self, value: str) -> None:
        with pytest.raises(ValidationError):
            PlanWorkflowConfig.model_validate({"meta_worktree": value})

    @pytest.mark.parametrize("value", ["untracked/plan-meta", "./untracked/x/y"])
    def test_meta_worktree_accepts_untracked_subdirectory(self, value: str) -> None:
        config = PlanWorkflowConfig.model_validate({"meta_worktree": value})
        assert config.meta_worktree.startswith("untracked/")

    def test_meta_branch_must_not_be_empty(self) -> None:
        with pytest.raises(ValidationError):
            PlanWorkflowConfig.model_validate({"meta_branch": ""})
