"""The meta worktree is shared by design: two write guards exempt it (Plan 00649 T6, T11f).

Real repositories and real ``git worktree add``; storage is switched on by the project
config, so the ``tree`` default is asserted to keep today's verdicts.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.support.git_fixtures import git_setup_timeout

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.project_containment import (
    ProjectContainmentHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.subagent_worktree_write_guard import (
    SubagentWorktreeWriteGuardHandler,
)
from claude_code_hooks_daemon.utils.git_repo import meta_worktree_for_checkout


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, timeout=git_setup_timeout()
    )


def _make(main: Path, storage: str) -> tuple[Path, Path]:
    config = main / ".claude" / "hooks-daemon.yaml"
    config.parent.mkdir(parents=True)
    config.write_text(f"version: '2.0'\nplan_workflow:\n  storage: {storage}\n")
    code = main / "untracked" / "worktrees" / "wt"
    meta = main / "untracked" / "plan-meta"
    _git(main, "worktree", "add", "-b", "feature", str(code))
    _git(main, "worktree", "add", "-b", "plans", str(meta))
    (meta / "00700-x").mkdir()
    return code.resolve(), meta.resolve()


@pytest.fixture
def hybrid(tmp_git_repo: Path) -> tuple[Path, Path, Path]:
    code, meta = _make(tmp_git_repo, "hybrid")
    return tmp_git_repo.resolve(), code, meta


@pytest.fixture
def tree(tmp_git_repo: Path) -> tuple[Path, Path, Path]:
    code, meta = _make(tmp_git_repo, "tree")
    return tmp_git_repo.resolve(), code, meta


def _event(target: Path, cwd: Path) -> dict[str, Any]:
    return {
        "hook_event_name": "PreToolUse",
        "tool_name": "Write",
        "tool_input": {"file_path": str(target), "content": "x"},
        "cwd": str(cwd),
        "agent_id": "agent-1",
    }


class TestMetaWorktreeForCheckout:
    def test_found_from_the_main_checkout(self, hybrid: tuple[Path, Path, Path]) -> None:
        main, _code, meta = hybrid
        assert meta_worktree_for_checkout(main) == meta

    def test_found_from_a_linked_worktree(self, hybrid: tuple[Path, Path, Path]) -> None:
        _main, code, meta = hybrid
        assert meta_worktree_for_checkout(code) == meta

    def test_none_in_tree_storage(self, tree: tuple[Path, Path, Path]) -> None:
        main, _code, _meta = tree
        assert meta_worktree_for_checkout(main) is None

    def test_none_outside_a_repository(self, tmp_path: Path) -> None:
        assert meta_worktree_for_checkout(tmp_path) is None


class TestSubagentWorktreeWriteGuard:
    def test_meta_worktree_write_is_allowed(self, hybrid: tuple[Path, Path, Path]) -> None:
        _main, code, meta = hybrid
        handler = SubagentWorktreeWriteGuardHandler()
        assert handler.matches(_event(meta / "00700-x" / "PLAN.md", code)) is False

    def test_meta_write_does_not_bind_the_agent(self, hybrid: tuple[Path, Path, Path]) -> None:
        main, _code, meta = hybrid
        handler = SubagentWorktreeWriteGuardHandler()
        handler.matches(_event(meta / "00700-x" / "PLAN.md", main))
        assert handler.binding_count() == 0

    def test_symlinked_plan_dir_write_is_allowed(self, hybrid: tuple[Path, Path, Path]) -> None:
        _main, code, meta = hybrid
        link = code / "CLAUDE" / "Plan"
        link.mkdir(parents=True)
        (link / "00700-x").symlink_to(meta / "00700-x")
        handler = SubagentWorktreeWriteGuardHandler()
        assert handler.matches(_event(link / "00700-x" / "PLAN.md", code)) is False

    def test_other_worktree_still_denied(self, hybrid: tuple[Path, Path, Path]) -> None:
        main, code, _meta = hybrid
        handler = SubagentWorktreeWriteGuardHandler()
        assert handler.matches(_event(main / "src" / "a.py", code)) is True

    def test_tree_storage_meta_path_is_still_denied(self, tree: tuple[Path, Path, Path]) -> None:
        _main, code, meta = tree
        handler = SubagentWorktreeWriteGuardHandler()
        assert handler.matches(_event(meta / "00700-x" / "PLAN.md", code)) is True


class TestProjectContainment:
    @staticmethod
    def _matches(root: Path, target: Path) -> bool:
        with patch(
            "claude_code_hooks_daemon.core.project_context.ProjectContext.project_root"
        ) as mock:
            mock.return_value = root
            handler = ProjectContainmentHandler()
            result = handler.handle(
                {"tool_name": "Write", "tool_input": {"file_path": str(target), "content": "x"}}
            )
        return result.decision is Decision.DENY

    def test_meta_worktree_write_from_a_linked_root_is_allowed(
        self, hybrid: tuple[Path, Path, Path]
    ) -> None:
        _main, code, meta = hybrid
        assert self._matches(code, meta / "00700-x" / "PLAN.md") is False

    def test_main_root_is_unchanged(self, hybrid: tuple[Path, Path, Path]) -> None:
        main, _code, meta = hybrid
        assert self._matches(main, meta / "00700-x" / "PLAN.md") is False

    def test_other_outside_path_still_denied(
        self, hybrid: tuple[Path, Path, Path], tmp_path_factory: pytest.TempPathFactory
    ) -> None:
        _main, code, _meta = hybrid
        outside = tmp_path_factory.mktemp("outside") / "x.md"
        assert self._matches(code, outside) is True

    def test_tree_storage_meta_path_is_still_denied_from_a_linked_root(
        self, tree: tuple[Path, Path, Path]
    ) -> None:
        main, code, _meta = tree
        elsewhere = main.parent / "elsewhere.md"
        assert self._matches(code, elsewhere) is True
