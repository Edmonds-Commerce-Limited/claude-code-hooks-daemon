"""Plan 00649 Task 2.2 (d): a plan path resolving into the meta worktree is a plan path."""

from pathlib import Path

from claude_code_hooks_daemon.config.models import Config
from claude_code_hooks_daemon.core.project_layout import ProjectLayout


def _hybrid_layout() -> ProjectLayout:
    config = Config.model_validate({"plan_workflow": {"storage": "hybrid"}})
    return ProjectLayout.from_config(config)


def _mount(root: Path) -> None:
    meta = root / "untracked" / "plan-meta" / "00700-x"
    meta.mkdir(parents=True)
    (meta / "PLAN.md").write_text("x")
    plan_dir = root / "CLAUDE" / "Plan"
    plan_dir.mkdir(parents=True)
    (plan_dir / "00700-x").symlink_to(meta)


class TestMetaWorktreeField:
    def test_tree_storage_has_no_meta_worktree(self) -> None:
        assert ProjectLayout.from_config(Config()).meta_worktree == ""

    def test_hybrid_storage_carries_meta_worktree(self) -> None:
        assert _hybrid_layout().meta_worktree == "untracked/plan-meta"

    def test_for_project_reuses_meta_worktree(self) -> None:
        layout = ProjectLayout.for_project(None, _hybrid_layout())
        assert layout.meta_worktree == "untracked/plan-meta"


class TestIsPlanPathRealpath:
    def test_meta_path_is_plan_path_with_root(self, tmp_path: Path) -> None:
        _mount(tmp_path)
        layout = _hybrid_layout()
        assert layout.is_plan_path("untracked/plan-meta/00700-x/PLAN.md", tmp_path) is True

    def test_meta_path_not_plan_path_without_root(self, tmp_path: Path) -> None:
        _mount(tmp_path)
        assert _hybrid_layout().is_plan_path("untracked/plan-meta/00700-x/PLAN.md") is False

    def test_logical_path_is_plan_path(self, tmp_path: Path) -> None:
        _mount(tmp_path)
        assert _hybrid_layout().is_plan_path("CLAUDE/Plan/00700-x/PLAN.md", tmp_path) is True

    def test_tree_storage_meta_path_is_not_plan_path(self, tmp_path: Path) -> None:
        _mount(tmp_path)
        layout = ProjectLayout.from_config(Config())
        assert layout.is_plan_path("untracked/plan-meta/00700-x/PLAN.md", tmp_path) is False


class TestLogicalPlanPath:
    def test_maps_meta_path_back(self, tmp_path: Path) -> None:
        _mount(tmp_path)
        real = tmp_path / "untracked" / "plan-meta" / "00700-x" / "PLAN.md"
        assert _hybrid_layout().logical_plan_path(real, tmp_path) == "CLAUDE/Plan/00700-x/PLAN.md"

    def test_resolves_symlinked_input(self, tmp_path: Path) -> None:
        _mount(tmp_path)
        linked = tmp_path / "CLAUDE" / "Plan" / "00700-x" / "PLAN.md"
        assert _hybrid_layout().logical_plan_path(linked, tmp_path) == "CLAUDE/Plan/00700-x/PLAN.md"

    def test_none_outside_meta(self, tmp_path: Path) -> None:
        _mount(tmp_path)
        assert _hybrid_layout().logical_plan_path(tmp_path / "src" / "a.py", tmp_path) is None

    def test_none_in_tree_storage(self, tmp_path: Path) -> None:
        _mount(tmp_path)
        real = tmp_path / "untracked" / "plan-meta" / "00700-x" / "PLAN.md"
        assert ProjectLayout.from_config(Config()).logical_plan_path(real, tmp_path) is None
