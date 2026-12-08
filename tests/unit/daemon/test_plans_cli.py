"""``hooks-daemon plans ...`` and the two-store ``find-plan`` (Plan 00649, Task 2.1)."""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

import pytest
from tests.support.git_fixtures import git_setup_timeout

from claude_code_hooks_daemon.config.models import Config
from claude_code_hooks_daemon.daemon.cli import cmd_find_plan
from claude_code_hooks_daemon.daemon.plans_cli import cmd_plans
from claude_code_hooks_daemon.handlers.utils.plan_numbering import next_plan_number_with_notice
from claude_code_hooks_daemon.plans_meta import INDEX_NAME


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=True,
        timeout=git_setup_timeout(),
    ).stdout


def _make_project(root: Path, storage: str | None) -> None:
    root.mkdir(parents=True)
    _git(root, "init", "--quiet", "-b", "main")
    _git(root, "config", "user.email", "plans-tester@test.invalid")
    _git(root, "config", "user.name", "Plans Tester")
    old = root / "CLAUDE" / "Plan" / "00001-old"
    old.mkdir(parents=True)
    (old / "PLAN.md").write_text("# Plan 00001: old plan\n\n**Status**: Complete\n")
    (root / ".gitignore").write_text("/untracked/\n")
    if storage is not None:
        config = root / ".claude" / "hooks-daemon.yaml"
        config.parent.mkdir()
        config.write_text(
            f'version: "2.0"\nplan_workflow:\n  enabled: true\n  storage: {storage}\n'
        )
    _git(root, "add", "-A")
    _git(root, "commit", "--quiet", "-m", "init")


def _plans(root: Path, verb: str, *, paths: list[str] | None = None, **extra: object) -> int:
    args = argparse.Namespace(
        plans_verb=verb,
        project_root=str(root),
        paths=paths or [],
        message=extra.pop("message", None),
        if_enabled=extra.pop("if_enabled", False),
        quiet=extra.pop("quiet", False),
        field=extra.pop("field", None),
    )
    return cmd_plans(args)


def _find(root: Path, query: str) -> argparse.Namespace:
    return argparse.Namespace(query=[query] if query else [], project_root=str(root), body=False)


@pytest.fixture
def hybrid(tmp_path: Path) -> Path:
    root = tmp_path / "hybrid"
    _make_project(root, "hybrid")
    return root


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    root = tmp_path / "tree"
    _make_project(root, None)
    return root


def _create_plan(root: Path, folder: str) -> None:
    plan = root / "untracked" / "plan-meta" / folder
    plan.mkdir()
    (plan / "PLAN.md").write_text(f"# Plan {folder[:5]}: fresh plan\n\n**Status**: Not Started\n")


class TestPlansVerbs:
    def test_mount_creates_branch_and_worktree(
        self, hybrid: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert _plans(hybrid, "mount") == 0
        assert (hybrid / "untracked" / "plan-meta" / INDEX_NAME).is_file()
        assert "plans" in capsys.readouterr().out

    def test_mount_in_tree_mode_fails_fast(
        self, tree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert _plans(tree, "mount") == 1
        assert "storage" in capsys.readouterr().err

    def test_mount_if_enabled_is_silent_in_tree_mode(
        self, tree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert _plans(tree, "mount", if_enabled=True, quiet=True) == 0
        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err == ""
        assert not (tree / "untracked" / "plan-meta").exists()

    def test_commit_then_push_without_remote(
        self, hybrid: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _plans(hybrid, "mount")
        _create_plan(hybrid, "00002-fresh")
        _plans(hybrid, "mount")
        code = _plans(hybrid, "commit", paths=["CLAUDE/Plan/00002-fresh"], message="Plan 2")
        assert code == 0
        assert _git(hybrid, "log", "-1", "--format=%s", "plans").strip() == "Plan 2"
        assert _plans(hybrid, "push") == 0
        assert "no remote" in capsys.readouterr().out

    def test_commit_outside_meta_worktree_fails(
        self, hybrid: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _plans(hybrid, "mount")
        code = _plans(hybrid, "commit", paths=["CLAUDE/Plan/00001-old"], message="bad")
        assert code == 1
        assert "outside" in capsys.readouterr().err

    @pytest.mark.parametrize(("field", "expected"), [("storage", "hybrid"), ("highest", "0")])
    def test_query_prints_a_single_value(
        self, hybrid: Path, capsys: pytest.CaptureFixture[str], field: str, expected: str
    ) -> None:
        assert _plans(hybrid, "query", field=field) == 0
        assert capsys.readouterr().out.strip() == expected

    def test_query_worktree_prints_the_absolute_path(
        self, hybrid: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert _plans(hybrid, "query", field="worktree") == 0
        resolved = (hybrid / "untracked" / "plan-meta").resolve()
        assert capsys.readouterr().out.strip() == str(resolved)

    def test_query_storage_in_tree_mode(
        self, tree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert _plans(tree, "query", field="storage") == 0
        assert capsys.readouterr().out.strip() == "tree"


class TestFindPlanBothStores:
    def test_labels_each_store_when_hybrid(
        self, hybrid: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _plans(hybrid, "mount")
        _create_plan(hybrid, "00002-fresh")
        _plans(hybrid, "mount")
        capsys.readouterr()
        assert cmd_find_plan(_find(hybrid, "")) == 0
        lines = [line for line in capsys.readouterr().out.splitlines() if line.startswith("0000")]
        assert any("00001" in line and "tree" in line for line in lines)
        assert any("00002" in line and "plans" in line for line in lines)

    def test_finds_a_plans_only_plan_by_number(
        self, hybrid: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _plans(hybrid, "mount")
        _create_plan(hybrid, "00002-fresh")
        capsys.readouterr()
        assert cmd_find_plan(_find(hybrid, "2")) == 0
        assert "fresh plan" in capsys.readouterr().out

    def test_tree_mode_output_has_no_store_label(
        self, tree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert cmd_find_plan(_find(tree, "")) == 0
        out = capsys.readouterr().out
        assert out.splitlines()[0] == "00001  Complete      CLAUDE/Plan/00001-old"
        assert "tree" not in out


class TestNumberingAcrossStores:
    def test_next_number_counts_the_meta_branch(self, hybrid: Path) -> None:
        _plans(hybrid, "mount")
        _create_plan(hybrid, "00007-seven")
        number, _notice = next_plan_number_with_notice(
            hybrid / "CLAUDE" / "Plan" / "00008-x", "CLAUDE/Plan", hybrid, include_remote=False
        )
        assert number == "00008"

    def test_tree_mode_numbering_is_unchanged(self, tree: Path) -> None:
        number, _notice = next_plan_number_with_notice(
            tree / "CLAUDE" / "Plan" / "00002-x", "CLAUDE/Plan", tree, include_remote=False
        )
        assert number == "00002"

    def test_config_is_loaded_once_per_allocation(
        self, hybrid: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _plans(hybrid, "mount")
        calls: list[Path] = []
        original = Config.load_or_default

        def counting(path: Path) -> Config:
            calls.append(path)
            return original(path)

        monkeypatch.setattr(Config, "load_or_default", staticmethod(counting))
        next_plan_number_with_notice(
            hybrid / "CLAUDE" / "Plan" / "00002-x", "CLAUDE/Plan", hybrid, include_remote=False
        )
        assert len(calls) == 1
