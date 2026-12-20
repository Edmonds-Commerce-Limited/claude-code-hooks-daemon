"""``hooks-daemon plans ...`` and the two-store ``find-plan`` (Plan 00649, Task 2.1)."""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

import pytest
from tests.support.git_fixtures import git_setup_timeout

from claude_code_hooks_daemon import plans_meta
from claude_code_hooks_daemon.config.models import PlanWorkflowConfig
from claude_code_hooks_daemon.daemon.cli import cmd_find_plan
from claude_code_hooks_daemon.daemon.plans_cli import cmd_plans
from claude_code_hooks_daemon.handlers.utils.plan_numbering import next_plan_number_with_notice
from claude_code_hooks_daemon.plans_meta import INDEX_NAME
from claude_code_hooks_daemon.utils.git_repo import (
    load_plan_workflow_for_checkout,
    main_checkout_of,
)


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
        folder=extra.pop("folder", None),
        message_file=extra.pop("message_file", None),
        commit=extra.pop("commit", None),
        number=extra.pop("number", None),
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

    @pytest.mark.parametrize("quiet", [False, True])
    def test_mount_reports_unstamped_commits_when_hooks_dir_is_in_the_work_tree(
        self, hybrid: Path, capsys: pytest.CaptureFixture[str], quiet: bool
    ) -> None:
        (hybrid / ".githooks").mkdir()
        _git(hybrid, "config", "core.hooksPath", ".githooks")
        assert _plans(hybrid, "mount", quiet=quiet) == 0
        err = capsys.readouterr().err
        assert "commit-msg" in err
        assert "plans stamp" in err
        assert "unstamped" in err
        assert not (hybrid / ".githooks" / "commit-msg").exists()

    def test_mount_says_nothing_about_stamping_when_the_hook_is_installed(
        self, hybrid: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert _plans(hybrid, "mount", quiet=True) == 0
        assert capsys.readouterr().err == ""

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

    def test_index_add_writes_the_row_uncommitted(self, hybrid: Path) -> None:
        _plans(hybrid, "mount")
        assert _plans(hybrid, "index-add", folder="00700-new-thing") == 0
        meta = hybrid / "untracked" / "plan-meta"
        assert "](00700-new-thing/PLAN.md)" in (meta / INDEX_NAME).read_text()
        assert _git(meta, "status", "--porcelain").strip() == f"M {INDEX_NAME}"

    def test_index_check_passes_a_mounted_index(self, hybrid: Path) -> None:
        _plans(hybrid, "mount")
        assert _plans(hybrid, "index-check") == 0

    def test_index_check_refuses_an_old_table_with_rows_and_writes_nothing(
        self, hybrid: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _plans(hybrid, "mount")
        meta = hybrid / "untracked" / "plan-meta"
        index = meta / INDEX_NAME
        table = "| Plan | Status | Description |\n| ---- | ------ | ----------- |\n"
        index.write_text(index.read_text() + table + "| 00002 | Not Started | early |\n")
        before = index.read_text()
        assert _plans(hybrid, "index-check") == 1
        assert "table" in capsys.readouterr().err
        assert index.read_text() == before

    def test_index_add_refuses_a_bad_folder_name(
        self, hybrid: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _plans(hybrid, "mount")
        assert _plans(hybrid, "index-add", folder="../x") == 1
        assert "not a plan folder name" in capsys.readouterr().err

    def test_stamp_writes_the_trailer(self, hybrid: Path, tmp_path: Path) -> None:
        _plans(hybrid, "mount")
        message = tmp_path / "msg"
        message.write_text("Change\n")
        assert _plans(hybrid, "stamp", message_file=str(message)) == 0
        assert "Plan-Commit:" in message.read_text()

    def test_stamp_if_enabled_is_silent_in_tree_mode(
        self, tree: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        message = tmp_path / "msg"
        message.write_text("Change\n")
        assert _plans(tree, "stamp", message_file=str(message), if_enabled=True) == 0
        assert message.read_text() == "Change\n"
        captured = capsys.readouterr()
        assert captured.out == captured.err == ""

    def test_state_prints_the_stamped_plan(
        self, hybrid: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _plans(hybrid, "mount")
        _create_plan(hybrid, "00700-shown")
        _plans(hybrid, "commit", paths=["untracked/plan-meta/00700-shown"], message="add 700")
        message = tmp_path / "msg"
        message.write_text("Change\n")
        _plans(hybrid, "stamp", message_file=str(message))
        _git(hybrid, "commit", "--quiet", "--allow-empty", "-F", str(message))
        capsys.readouterr()
        assert _plans(hybrid, "state", commit="HEAD", number=700) == 0
        out = capsys.readouterr().out
        assert "00700-shown/PLAN.md" in out
        assert "# Plan 00700" in out

    def test_state_of_an_unstamped_commit_fails(
        self, hybrid: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _plans(hybrid, "mount")
        assert _plans(hybrid, "state", commit="HEAD", number=None) == 1
        assert "no Plan-Commit" in capsys.readouterr().err

    def test_index_add_in_tree_mode_fails_fast(
        self, tree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert _plans(tree, "index-add", folder="00700-new-thing") == 1
        assert capsys.readouterr().err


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
        original = load_plan_workflow_for_checkout

        def counting(path: Path) -> PlanWorkflowConfig:
            calls.append(path)
            return original(path)

        monkeypatch.setattr(
            "claude_code_hooks_daemon.plans_meta.load_plan_workflow_for_checkout", counting
        )
        next_plan_number_with_notice(
            hybrid / "CLAUDE" / "Plan" / "00002-x", "CLAUDE/Plan", hybrid, include_remote=False
        )
        assert len(calls) == 1


@pytest.fixture
def other_seat(tmp_path: Path) -> Path:
    """A clone of a hybrid project that another seat gave plan 00002 on ``plans``.

    The clone's config says hybrid and ``plans mount`` was never run in it.
    """
    first = tmp_path / "first"
    _make_project(first, "hybrid")
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "--quiet", "--bare", "-b", "main", str(origin))
    _git(first, "remote", "add", "origin", str(origin))
    _git(first, "push", "--quiet", "origin", "main")
    _plans(first, "mount")
    _create_plan(first, "00002-fresh")
    _plans(first, "mount")
    assert _plans(first, "commit", paths=["CLAUDE/Plan/00002-fresh"], message="Plan 2") == 0
    _git(first, "push", "--quiet", "origin", "plans")
    second = tmp_path / "second"
    _git(tmp_path, "clone", "--quiet", str(origin), str(second))
    _git(second, "config", "user.email", "plans-tester@test.invalid")
    _git(second, "config", "user.name", "Plans Tester")
    assert not (second / "untracked" / "plan-meta").exists()
    return second


class TestUnmountedHybridCheckout:
    """Config says ``storage: hybrid`` but ``plans mount`` never ran in this checkout."""

    def test_find_plan_reads_the_plan_from_origin(
        self, other_seat: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert cmd_find_plan(_find(other_seat, "2")) == 0
        assert "fresh plan" in capsys.readouterr().out
        assert not (other_seat / "untracked" / "plan-meta").exists()

    def test_numbering_counts_the_plan_on_origin(self, other_seat: Path) -> None:
        number, _notice = next_plan_number_with_notice(
            other_seat / "CLAUDE" / "Plan" / "00003-x",
            "CLAUDE/Plan",
            other_seat,
            include_remote=False,
        )
        assert number == "00003"

    def test_query_highest_counts_the_plan_on_origin(
        self, other_seat: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert _plans(other_seat, "query", field="highest") == 0
        assert capsys.readouterr().out.strip() == "2"

    @pytest.mark.parametrize("verb", ["commit", "push", "index-add", "index-check"])
    def test_the_verbs_that_need_the_worktree_name_plans_mount(
        self, other_seat: Path, capsys: pytest.CaptureFixture[str], verb: str
    ) -> None:
        extra: dict[str, object] = {"message": "m", "folder": "00003-x"}
        code = _plans(other_seat, verb, paths=["CLAUDE/Plan/00002-fresh"], **extra)
        captured = capsys.readouterr()
        assert code == 1
        assert "plans mount" in captured.err
        assert "Traceback" not in captured.err
        assert not (other_seat / "untracked" / "plan-meta").exists()

    def test_state_of_a_commit_names_plans_mount(
        self, other_seat: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert _plans(other_seat, "state", commit="HEAD") == 1
        assert "Traceback" not in capsys.readouterr().err


def _launcher(root: Path) -> Path:
    launcher = root / "bin" / "hooks-daemon"
    launcher.parent.mkdir(exist_ok=True)
    launcher.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$(dirname "$0")/calls.txt"\n')
    launcher.chmod(0o755)
    return launcher


class TestRunnableAdvice:
    def test_unmounted_refusal_names_the_launcher_and_the_project_root(
        self, other_seat: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        launcher = _launcher(other_seat)
        assert _plans(other_seat, "index-check") == 1
        err = capsys.readouterr().err
        assert f"{launcher} plans mount --project-root {other_seat}" in err

    def test_the_pasted_stamp_snippet_runs_the_launcher(
        self, hybrid: Path, capsys: pytest.CaptureFixture[str], tmp_path: Path
    ) -> None:
        launcher = _launcher(hybrid)
        (hybrid / ".githooks").mkdir()
        _git(hybrid, "config", "core.hooksPath", ".githooks")
        _plans(hybrid, "mount", quiet=True)
        err = capsys.readouterr().err
        snippet = err[err.index("ROOT=") : err.index("\ndone") + 5]
        message = tmp_path / "msg"
        message.write_text("subject\n")

        run = subprocess.run(
            ["sh", "-c", f"{snippet}\nexit 0", "hook", str(message)],
            cwd=hybrid,
            capture_output=True,
            text=True,
            check=False,
            timeout=git_setup_timeout(),
        )

        assert run.returncode == 0, run.stderr
        calls = (launcher.parent / "calls.txt").read_text()
        assert f"plans stamp {message} --if-enabled --project-root {hybrid}" in calls

    def test_a_chained_local_hook_is_named_as_the_reason(
        self, hybrid: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        hooks = hybrid / ".git" / "hooks"
        hooks.mkdir(exist_ok=True)
        (hooks / "commit-msg").write_text("#!/bin/sh\nexit 0\n")
        (hooks / "commit-msg.local").write_text("#!/bin/sh\nexit 0\n")
        assert _plans(hybrid, "mount", quiet=True) == 0
        err = capsys.readouterr().err
        assert "commit-msg.local" in err
        assert "core.hooksPath" not in err

    def test_a_hooks_path_outside_the_work_tree_is_named_as_the_reason(
        self, hybrid: Path, capsys: pytest.CaptureFixture[str], tmp_path: Path
    ) -> None:
        shared = tmp_path / "shared-hooks"
        shared.mkdir()
        _git(hybrid, "config", "core.hooksPath", str(shared))
        assert _plans(hybrid, "mount", quiet=True) == 0
        err = capsys.readouterr().err
        assert "core.hooksPath" in err
        assert "inside the work tree" not in err


class TestOneConfigSourceForVerbs:
    @staticmethod
    def _linked(main: Path, storage: str) -> Path:
        linked = main.parent / "linked"
        _git(main, "worktree", "add", "--quiet", "-b", "older", str(linked))
        (linked / ".claude").mkdir(exist_ok=True)
        (linked / ".claude" / "hooks-daemon.yaml").write_text(
            f'version: "2.0"\nplan_workflow:\n  enabled: true\n  storage: {storage}\n'
        )
        _git(linked, "add", "-A")
        _git(linked, "commit", "--quiet", "-m", "older config")
        return linked

    def test_query_storage_follows_the_main_checkout(
        self, hybrid: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        linked = self._linked(hybrid, "tree")
        assert _plans(linked, "query", field="storage") == 0
        assert capsys.readouterr().out.strip() == "hybrid"

    def test_numbering_in_an_older_worktree_counts_the_plans_branch(self, hybrid: Path) -> None:
        _plans(hybrid, "mount")
        _create_plan(hybrid, "00007-seven")
        linked = self._linked(hybrid, "tree")
        number, _notice = next_plan_number_with_notice(
            linked / "CLAUDE" / "Plan" / "00008-x", "CLAUDE/Plan", linked, include_remote=False
        )
        assert number == "00008"

    def test_a_worktree_saying_hybrid_follows_a_tree_main(
        self, tree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        linked = self._linked(tree, "hybrid")
        assert _plans(linked, "query", field="storage") == 0
        assert capsys.readouterr().out.strip() == "tree"


class TestMainCheckoutRuleForReaders:
    """find-plan and the pre-push guard read the clone's config, from any worktree."""

    def test_find_plan_from_an_older_worktree_searches_the_plans_branch(
        self, hybrid: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _plans(hybrid, "mount")
        _create_plan(hybrid, "00002-fresh")
        linked = TestOneConfigSourceForVerbs._linked(hybrid, "tree")
        capsys.readouterr()
        assert cmd_find_plan(_find(linked, "2")) == 0
        out = capsys.readouterr().out
        assert "fresh plan" in out
        assert "[plans]" in out

    def test_find_plan_takes_the_plan_directory_from_the_same_config(
        self, hybrid: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        linked = TestOneConfigSourceForVerbs._linked(hybrid, "tree")
        (linked / ".claude" / "hooks-daemon.yaml").write_text(
            'version: "2.0"\nplan_workflow:\n  enabled: true\n  storage: hybrid\n'
            "  directory: elsewhere/Plan\n"
        )
        capsys.readouterr()
        assert cmd_find_plan(_find(linked, "1")) == 0
        assert "CLAUDE/Plan/00001-old" in capsys.readouterr().out

    @staticmethod
    def _linked_with_own_plan_dir(main: Path) -> Path:
        """A linked worktree whose branch keeps its plans under ``elsewhere/Plan``."""
        linked = main.parent / "linked"
        _git(main, "worktree", "add", "--quiet", "-b", "own-dir", str(linked))
        (linked / ".claude").mkdir(exist_ok=True)
        (linked / ".claude" / "hooks-daemon.yaml").write_text(
            'version: "2.0"\nplan_workflow:\n  enabled: true\n  storage: tree\n'
            "  directory: elsewhere/Plan\n"
        )
        plan = linked / "elsewhere" / "Plan" / "00412-branch-plan"
        plan.mkdir(parents=True)
        (plan / "PLAN.md").write_text("# Plan 00412: branch plan\n\n**Status**: Not Started\n")
        return linked

    def test_tree_storage_find_plan_uses_the_worktrees_own_plan_directory(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        main = tmp_path / "tree-with-config"
        _make_project(main, "tree")
        linked = self._linked_with_own_plan_dir(main)
        capsys.readouterr()
        assert cmd_find_plan(_find(linked, "412")) == 0
        assert "elsewhere/Plan/00412-branch-plan" in capsys.readouterr().out

    def test_tree_storage_find_plan_without_a_main_config_uses_the_worktrees_directory(
        self, tree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        linked = self._linked_with_own_plan_dir(tree)
        capsys.readouterr()
        assert cmd_find_plan(_find(linked, "412")) == 0
        assert "elsewhere/Plan/00412-branch-plan" in capsys.readouterr().out

    def test_find_plan_reports_an_invalid_main_config_without_a_traceback(
        self, hybrid: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        (hybrid / ".claude" / "hooks-daemon.yaml").write_text(
            'version: "2.0"\nplan_workflow:\n  storage: sideways\n'
        )
        assert cmd_find_plan(_find(hybrid, "1")) == 2
        err = capsys.readouterr().err
        assert "plan_workflow" in err
        assert "Traceback" not in err

    def test_an_invalid_main_config_is_a_plans_error(self, hybrid: Path) -> None:
        (hybrid / ".claude" / "hooks-daemon.yaml").write_text("plan_workflow: [unclosed\n")
        with pytest.raises(plans_meta.PlansError, match="plan_workflow"):
            plans_meta.load_plans_meta(hybrid)

    def test_a_missing_main_config_means_tree(self, tree: Path) -> None:
        assert not plans_meta.load_plans_meta(tree).enabled

    def test_the_pre_push_guard_publishes_with_the_clones_storage(
        self, hybrid: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from claude_code_hooks_daemon import pre_push_guard

        linked = TestOneConfigSourceForVerbs._linked(hybrid, "tree")
        seen: list[bool] = []

        def record(meta: plans_meta.PlansMeta, lines: object) -> None:
            seen.append(meta.enabled)

        monkeypatch.setattr("claude_code_hooks_daemon.plans_link.publish_stamped_plans", record)
        pre_push_guard._publish_stamped_plans(linked, [])
        assert seen == [True]


class TestMainCheckoutResolution:
    def test_a_linked_worktree_resolves_to_the_main_checkout(self, hybrid: Path) -> None:
        linked = TestOneConfigSourceForVerbs._linked(hybrid, "tree")
        assert main_checkout_of(linked) == hybrid

    def test_a_bare_clone_falls_back_to_the_checkout_itself(self, tmp_path: Path) -> None:
        bare = tmp_path / "bare.git"
        _git(tmp_path, "init", "--quiet", "--bare", str(bare))
        assert main_checkout_of(bare) == bare

    def test_a_separate_git_dir_falls_back_to_the_checkout_itself(self, tmp_path: Path) -> None:
        work = tmp_path / "work"
        work.mkdir()
        _git(
            tmp_path,
            "init",
            "--quiet",
            "--separate-git-dir",
            str(tmp_path / "elsewhere"),
            str(work),
        )
        assert main_checkout_of(work) == work

    def test_outside_git_it_is_the_directory_itself(self, tmp_path: Path) -> None:
        assert main_checkout_of(tmp_path) == tmp_path
