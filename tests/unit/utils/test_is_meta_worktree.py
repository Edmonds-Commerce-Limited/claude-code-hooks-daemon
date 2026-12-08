"""The one shared ``is_meta_worktree`` predicate and its config loader (Plan 00649, Task 2.2)."""

from __future__ import annotations

from pathlib import Path

from claude_code_hooks_daemon.core.worktree_side import classify_listing
from claude_code_hooks_daemon.utils.git_repo import (
    MetaWorktreeSpec,
    WorktreeRecord,
    is_meta_worktree,
    load_meta_worktree_spec,
)


def write_config(main: Path, storage: str) -> None:
    """Write a project config with the given plan_workflow storage."""
    config = main / ".claude" / "hooks-daemon.yaml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(f"version: '2.0'\nplan_workflow:\n  storage: {storage}\n")


def record(path: Path, branch: str | None) -> WorktreeRecord:
    """A worktree record with nothing special about it."""
    return WorktreeRecord(path=path, branch=branch, locked=False, prunable=False)


class TestLoadSpec:
    """The spec exists only when storage is not ``tree``."""

    def test_tree_mode_has_no_spec(self, tmp_path: Path) -> None:
        write_config(tmp_path, "tree")
        assert load_meta_worktree_spec(tmp_path) is None

    def test_missing_config_has_no_spec(self, tmp_path: Path) -> None:
        assert load_meta_worktree_spec(tmp_path) is None

    def test_hybrid_spec_names_branch_and_worktree(self, tmp_path: Path) -> None:
        write_config(tmp_path, "hybrid")
        assert load_meta_worktree_spec(tmp_path) == MetaWorktreeSpec(
            branch="plans", worktree=tmp_path / "untracked/plan-meta"
        )

    def test_a_block_this_version_cannot_validate_does_not_hide_the_spec(
        self, tmp_path: Path
    ) -> None:
        config = tmp_path / ".claude" / "hooks-daemon.yaml"
        config.parent.mkdir(parents=True)
        config.write_text(
            "version: '2.0'\nteam_seat:\n  detection: sometimes\n"
            "plan_workflow:\n  storage: hybrid\n"
        )
        assert load_meta_worktree_spec(tmp_path) == MetaWorktreeSpec(
            branch="plans", worktree=tmp_path / "untracked/plan-meta"
        )


class TestPredicate:
    """The configured path or the configured branch marks a meta worktree."""

    spec = MetaWorktreeSpec(branch="plans", worktree=Path("/main/untracked/plan-meta"))

    def test_tree_mode_is_never_meta(self) -> None:
        assert not is_meta_worktree(Path("/main/untracked/plan-meta"), "plans", None)

    def test_the_configured_path_is_meta(self) -> None:
        assert is_meta_worktree(Path("/main/untracked/plan-meta"), None, self.spec)

    def test_any_worktree_on_the_meta_branch_is_meta(self) -> None:
        assert is_meta_worktree(Path("/elsewhere/wt"), "plans", self.spec)

    def test_a_code_worktree_is_not_meta(self) -> None:
        assert not is_meta_worktree(Path("/main/untracked/wt"), "feature", self.spec)

    def test_a_symlinked_path_to_the_meta_worktree_is_meta(self, tmp_path: Path) -> None:
        real = tmp_path / "main" / "untracked" / "plan-meta"
        real.mkdir(parents=True)
        alias = tmp_path / "alias"
        alias.symlink_to(real, target_is_directory=True)
        spec = MetaWorktreeSpec(branch="plans", worktree=real)
        assert is_meta_worktree(alias, None, spec)

    def test_a_symlinked_spec_path_matches_the_real_one(self, tmp_path: Path) -> None:
        real = tmp_path / "real"
        real.mkdir()
        alias = tmp_path / "alias"
        alias.symlink_to(real, target_is_directory=True)
        spec = MetaWorktreeSpec(branch="plans", worktree=alias)
        assert is_meta_worktree(real, "detached", spec)


class TestClassifyListingLeavesMetaAlone:
    """The classification every acting module reads drops the meta worktree."""

    def test_meta_worktree_is_not_classified_in_hybrid_mode(self, tmp_path: Path) -> None:
        main = tmp_path / "main"
        meta = main / "untracked" / "plan-meta"
        code = main / "untracked" / "wt"
        for directory in (meta, code):
            directory.mkdir(parents=True)
        write_config(main, "hybrid")
        records = (
            record(main, "main"),
            record(code, "feature"),
            record(meta, "plans"),
        )
        classified = classify_listing(records, main / ".git")
        assert [item.record.path for item in classified] == [main, code]

    def test_tree_mode_classifies_every_record(self, tmp_path: Path) -> None:
        main = tmp_path / "main"
        other = main / "untracked" / "plan-meta"
        other.mkdir(parents=True)
        write_config(main, "tree")
        records = (record(main, "main"), record(other, "plans"))
        classified = classify_listing(records, main / ".git")
        assert [item.record.path for item in classified] == [main, other]
