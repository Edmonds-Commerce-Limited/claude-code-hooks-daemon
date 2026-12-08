"""Plan 00649 Task 2.2: ProjectLayout carries the meta worktree path."""

from claude_code_hooks_daemon.config.models import Config
from claude_code_hooks_daemon.core.project_layout import ProjectLayout


def _hybrid_layout() -> ProjectLayout:
    config = Config.model_validate({"plan_workflow": {"storage": "hybrid"}})
    return ProjectLayout.from_config(config)


class TestMetaWorktreeField:
    def test_tree_storage_has_no_meta_worktree(self) -> None:
        assert ProjectLayout.from_config(Config()).meta_worktree == ""

    def test_hybrid_storage_carries_meta_worktree(self) -> None:
        assert _hybrid_layout().meta_worktree == "untracked/plan-meta"

    def test_for_project_reuses_meta_worktree(self) -> None:
        layout = ProjectLayout.for_project(None, _hybrid_layout())
        assert layout.meta_worktree == "untracked/plan-meta"


class TestIsPlanPathIgnoresMetaWorktree:
    def test_meta_path_is_not_a_logical_plan_path(self) -> None:
        assert _hybrid_layout().is_plan_path("untracked/plan-meta/00700-x/PLAN.md") is False

    def test_logical_path_is_plan_path(self) -> None:
        assert _hybrid_layout().is_plan_path("CLAUDE/Plan/00700-x/PLAN.md") is True
