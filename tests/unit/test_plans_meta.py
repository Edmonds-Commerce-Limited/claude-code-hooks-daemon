"""Hybrid plan storage on an orphan ``plans`` branch (Plan 00649, Task 2.1).

Every test runs real git in a scratch repository: the point of the design is
what git does, so a mock would prove nothing (see TRIALS.md T17, T18).
"""

from __future__ import annotations

import fcntl
import logging
import os
import shutil
import subprocess
import threading
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon import plans_meta
from claude_code_hooks_daemon.config.models import PlanWorkflowConfig
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.plan_finder import find_plans_in_ref
from claude_code_hooks_daemon.plan_qa.readme_index import ReadmeIndex, ReadmeSection
from claude_code_hooks_daemon.plans_meta import (
    PlansError,
    PlansMeta,
    add_index_row,
    commit_plans,
    find_meta_plans,
    meta_highest_number,
    mount,
    push_plans,
)
from tests.support.git_fixtures import git_setup_timeout

_IDENTITY = ("user.email", "plans-tester@test.invalid"), ("user.name", "Plans Tester")


def _git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=check,
        timeout=git_setup_timeout(),
    )


def _init_repo(root: Path) -> None:
    root.mkdir(parents=True)
    _git(root, "init", "--quiet", "-b", "main")
    for key, value in _IDENTITY:
        _git(root, "config", key, value)
    old = root / "CLAUDE" / "Plan" / "00001-old"
    old.mkdir(parents=True)
    (old / "PLAN.md").write_text("# Plan 00001: old\n\n**Status**: Complete\n")
    (root / ".gitignore").write_text("/untracked/\n")
    _git(root, "add", "-A")
    _git(root, "commit", "--quiet", "-m", "init")


def _meta_for(root: Path) -> PlansMeta:
    config = PlanWorkflowConfig.model_validate({"storage": "hybrid"})
    return PlansMeta.from_config(root, config)


def _new_plan(meta: PlansMeta, folder: str, text: str = "x") -> Path:
    plan = meta.worktree / folder
    plan.mkdir()
    (plan / "PLAN.md").write_text(f"# Plan {folder[:5]}: new\n\n**Status**: Not Started\n{text}\n")
    return plan


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    _init_repo(root)
    return root


@pytest.fixture
def remote_project(tmp_path: Path) -> Path:
    """A project whose ``origin`` is a bare repository."""
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "--quiet", "--bare", "-b", "main", str(origin))
    root = tmp_path / "proj"
    _init_repo(root)
    _git(root, "remote", "add", "origin", str(origin))
    _git(root, "push", "--quiet", "-u", "origin", "main")
    return root


def _second_clone(remote_project: Path, tmp_path: Path) -> Path:
    origin = _git(remote_project, "remote", "get-url", "origin").stdout.strip()
    clone = tmp_path / "clone-b"
    subprocess.run(
        ["git", "clone", "--quiet", origin, str(clone)], check=True, timeout=git_setup_timeout()
    )
    for key, value in _IDENTITY:
        _git(clone, "config", key, value)
    (clone / ".gitignore").write_text("/untracked/\n")
    return clone


class TestMount:
    def test_creates_orphan_branch_sharing_no_history(self, project: Path) -> None:
        meta = _meta_for(project)
        report = mount(meta)
        assert report.created_branch is True
        assert _git(project, "merge-base", "main", "plans", check=False).returncode == 1

    def test_creates_worktree_with_seeded_index(self, project: Path) -> None:
        meta = _meta_for(project)
        mount(meta)
        assert (meta.worktree / plans_meta.INDEX_NAME).is_file()
        gitattributes = (meta.worktree / ".gitattributes").read_text()
        assert "/README.md merge=union" in gitattributes
        assert _git(meta.worktree, "status", "--porcelain").stdout == ""

    def test_seeds_a_tracked_completed_archive(self, project: Path) -> None:
        """Plan QA's structure-archive-dirs blocks a plan root with no Completed/ archive.

        Git cannot track an empty folder, so the archive's own index is seeded.
        """
        meta = _meta_for(project)
        mount(meta)
        tracked = _git(meta.worktree, "ls-files").stdout.split()
        assert "Completed/README.md" in tracked

    @pytest.mark.parametrize("ledger_file", ["PLAN.md", "STATUS-INDEX.md", "NIGGLES.md"])
    def test_niggles_ledger_files_merge_by_union(self, project: Path, ledger_file: str) -> None:
        meta = _meta_for(project)
        mount(meta)
        path = f"00950-niggles-ledger-twenty/{ledger_file}"
        attribute = _git(meta.worktree, "check-attr", "merge", "--", path).stdout
        assert attribute.strip().endswith("merge: union")


# The v3.79.0 seed, verbatim. Every plans branch shares this root, whichever daemon
# version first created it; a newer seed is reached by one upgrade commit on top.
_V1_INDEX = (
    "# Plan Index (plans branch)\n"
    "\n"
    "Plans created since `plan_workflow.storage: hybrid` was switched on. Older plans are\n"
    "indexed in the plan directory's own index on the code branch; `find-plan` searches both.\n"
    "\n"
    "## Active Plans\n"
    "\n"
    "| Plan | Status | Description |\n"
    "| ---- | ------ | ----------- |\n"
)
_V1_ATTRIBUTES = "/README.md merge=union\n/Completed/README.md merge=union\n/*-niggles-ledger-*/PLAN.md merge=union\n"


def _old_branch(meta: PlansMeta) -> None:
    """A plans branch exactly as v3.79.0 left it: the root seed, nothing upgraded."""
    plans_meta._create_or_fetch_branch(meta)
    plans_meta._ensure_worktree(meta)


def _raw_commit(meta: PlansMeta, message: str) -> None:
    _git(meta.worktree, "add", "-A")
    _git(meta.worktree, "commit", "--quiet", "--no-verify", "-m", message)


class TestUpgradedIndexReadsOnlyItsOwnTable:
    """PR #671 review: a later table in another section is not rows of the v3.79.0 table."""

    def test_an_empty_table_before_a_later_section_table_is_removed(self) -> None:
        later = "\n## Other\n\n| A | B |\n| - | - |\n| 1 | 2 |\n"
        text = plans_meta._V1_INDEX_TEXT + later

        upgraded, has_rows = plans_meta._upgraded_index(text)

        assert not has_rows
        assert plans_meta._V1_TABLE not in upgraded
        assert upgraded.endswith(later)

    def test_a_table_with_its_own_rows_is_kept(self) -> None:
        text = plans_meta._V1_INDEX_TEXT + "| 00001 | Active | x |\n"

        assert plans_meta._upgraded_index(text) == (text, True)


class TestSeedUpgrade:
    """Review r1 risk 3: a branch seeded by v3.79.0 is upgraded, and every clone agrees."""

    def test_the_root_commit_is_still_the_v3_79_seed(self, project: Path) -> None:
        meta = _meta_for(project)
        mount(meta)
        root = _git(project, "rev-list", "--max-parents=0", "plans").stdout.strip()
        assert _git(project, "show", f"{root}:README.md").stdout == _V1_INDEX
        assert _git(project, "show", f"{root}:.gitattributes").stdout == _V1_ATTRIBUTES
        assert _git(project, "ls-tree", "--name-only", root).stdout.split() == [
            ".gitattributes",
            "README.md",
        ]

    def test_a_fresh_mount_upgrades_once_and_a_second_finds_it_current(self, project: Path) -> None:
        meta = _meta_for(project)
        assert mount(meta).seed == "upgraded"
        assert mount(meta).seed == "current"
        assert _git(project, "rev-list", "--count", "plans").stdout.strip() == "2"
        assert "| Plan |" not in (meta.worktree / "README.md").read_text()

    def test_two_clones_upgrading_apart_reach_the_same_tip(
        self, remote_project: Path, tmp_path: Path
    ) -> None:
        first = _meta_for(remote_project)
        mount(first)
        clone = _second_clone(remote_project, tmp_path)
        mount(_meta_for(clone))
        tip_a = _git(remote_project, "rev-parse", "plans").stdout
        tip_b = _git(clone, "rev-parse", "plans").stdout
        assert tip_a == tip_b

    def test_clones_that_upgrade_on_different_parents_merge_to_one_seed(
        self, remote_project: Path, tmp_path: Path
    ) -> None:
        """Review r2 suggestion 4: two upgrade commits on different parents still converge."""
        a = _meta_for(remote_project)
        _old_branch(a)
        _new_plan(a, "00002-early")
        _raw_commit(a, "Plan 00002: made under v3.79.0")
        _git(remote_project, "push", "--quiet", "origin", "plans")

        b = _meta_for(_second_clone(remote_project, tmp_path))
        assert mount(b).seed == "upgraded"
        commit_plans(b, [_new_plan(b, "00004-from-b")], "Plan 00004: from b")
        assert push_plans(b).pushed is True

        _new_plan(a, "00003-from-a")
        _raw_commit(a, "Plan 00003: made under v3.79.0")
        assert mount(a).seed == "upgraded"
        assert push_plans(a).pushed is True

        tracked = _git(a.worktree, "ls-files").stdout.split()
        for path in ("00002-early/PLAN.md", "00003-from-a/PLAN.md", "00004-from-b/PLAN.md"):
            assert path in tracked
        assert "Completed/README.md" in tracked
        assert (a.worktree / ".gitattributes").read_text() == plans_meta._ATTRIBUTES_TEXT
        assert "| Plan |" not in (a.worktree / "README.md").read_text()
        assert _git(a.worktree, "status", "--porcelain").stdout == ""
        assert mount(a).seed == "current"

    def test_an_old_branch_with_a_plan_is_upgraded_and_keeps_the_plan(self, project: Path) -> None:
        meta = _meta_for(project)
        _old_branch(meta)
        _new_plan(meta, "00002-early")
        _raw_commit(meta, "Plan 00002: made under v3.79.0")
        report = mount(meta)
        assert report.seed == "upgraded"
        tracked = _git(meta.worktree, "ls-files").stdout.split()
        assert "00002-early/PLAN.md" in tracked
        assert "Completed/README.md" in tracked
        assert (meta.worktree / ".gitattributes").read_text() == plans_meta._ATTRIBUTES_TEXT
        assert _git(meta.worktree, "status", "--porcelain").stdout == ""

    def test_a_table_holding_rows_is_left_for_a_person(self, project: Path) -> None:
        meta = _meta_for(project)
        _old_branch(meta)
        index = meta.worktree / "README.md"
        index.write_text(index.read_text() + "| 00002 | Not Started | early |\n")
        _raw_commit(meta, "a row in the old table")
        before = index.read_text()
        report = mount(meta)
        assert report.seed.startswith("manual")
        assert "table" in report.seed
        assert index.read_text() == before
        assert (meta.worktree / "Completed" / "README.md").is_file()
        with pytest.raises(PlansError, match="table"):
            add_index_row(meta, "00003-next")

    def test_an_uncommitted_seed_edit_is_never_overwritten(self, project: Path) -> None:
        meta = _meta_for(project)
        _old_branch(meta)
        index = meta.worktree / "README.md"
        index.write_text(index.read_text() + "work in progress\n")
        report = mount(meta)
        assert report.seed.startswith("manual")
        assert index.read_text().endswith("work in progress\n")
        assert _git(project, "rev-list", "--count", "plans").stdout.strip() == "1"

    def test_an_interrupted_upgrade_is_finished_by_the_next_mount(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Review r2: files written but never committed must not read as current."""
        meta = _meta_for(project)
        real_git = plans_meta._git

        def refuse_commit(cwd: Path, *args: str, **kwargs: Any) -> str:
            if args and args[0] == "commit":
                raise PlansError("git commit failed: interrupted")
            return real_git(cwd, *args, **kwargs)

        monkeypatch.setattr(plans_meta, "_git", refuse_commit)
        report = mount(meta)
        assert report.seed.startswith("manual")
        assert report.stamp_hook != ""
        monkeypatch.setattr(plans_meta, "_git", real_git)
        assert mount(meta).seed == "upgraded"
        assert _git(meta.worktree, "status", "--porcelain").stdout == ""
        committed = _git(meta.worktree, "show", "HEAD:.gitattributes").stdout
        assert committed == plans_meta._ATTRIBUTES_TEXT
        assert _git(project, "rev-list", "--count", "plans").stdout.strip() == "2"

    def test_index_check_refuses_while_the_upgrade_is_written_but_not_committed(
        self, project: Path
    ) -> None:
        """Review r3 A: a pending upgrade must not ride into a plan commit."""
        meta = _meta_for(project)
        _old_branch(meta)
        index = meta.worktree / "README.md"
        index.write_text(index.read_text().replace(_V1_INDEX[len(plans_meta._INDEX_TEXT) :], ""))
        assert "| Plan |" not in index.read_text()
        with pytest.raises(PlansError, match="plans mount"):
            plans_meta.check_index(meta)

    def test_a_staged_seed_edit_is_never_committed_over(self, project: Path) -> None:
        """Review r3 B: the work tree matches HEAD, but the index holds an edit."""
        meta = _meta_for(project)
        _old_branch(meta)
        index = meta.worktree / "README.md"
        original = index.read_text()
        index.write_text(original + "staged work\n")
        _git(meta.worktree, "add", "README.md")
        index.write_text(original)
        report = mount(meta)
        assert report.seed.startswith("manual")
        assert "staged work" in _git(meta.worktree, "diff", "--cached").stdout
        assert _git(project, "rev-list", "--count", "plans").stdout.strip() == "1"

    @pytest.mark.parametrize("failing_verb", ["ls-tree", "show"])
    def test_a_git_failure_reading_head_is_not_taken_for_a_missing_file(
        self, project: Path, monkeypatch: pytest.MonkeyPatch, failing_verb: str
    ) -> None:
        """Review r3 C, r4 1: only "no such path in HEAD" means absent; a failure raises."""
        meta = _meta_for(project)
        mount(meta)
        assert plans_meta._committed_text(meta, "no-such-file") is None
        real_run_git = plans_meta.run_git

        def failing(cwd: Path, *args: str, **kwargs: Any) -> Any:
            if args[:1] == (failing_verb,):
                return subprocess.CompletedProcess(list(args), 128, "", "fatal: timed out")
            return real_run_git(cwd, *args, **kwargs)

        monkeypatch.setattr(plans_meta, "run_git", failing)
        for name in ("README.md", "no-such-file"):
            if failing_verb == "show" and name == "no-such-file":
                continue
            with pytest.raises(PlansError, match="timed out"):
                plans_meta._committed_text(meta, name)

    def test_index_add_on_a_branch_not_yet_upgraded_says_to_mount(self, project: Path) -> None:
        meta = _meta_for(project)
        _old_branch(meta)
        with pytest.raises(PlansError, match="plans mount") as caught:
            add_index_row(meta, "00003-next")
        assert "rewrite each row" not in str(caught.value)


class TestIndexRow:
    """A new plan's index row on plans, written for ``mkplan.bash`` (Plan 00649).

    ``mkplan.bash`` commits a new plan on plans at once, so plan QA's
    index-at-birth sees the commit; the row must be in that same commit.
    """

    def test_adds_a_row_plan_qa_reads_under_active_plans(self, project: Path) -> None:
        """Plan QA reads ``- [NNNNN: Title](link) - Status`` rows; a table row is not one."""
        meta = _meta_for(project)
        mount(meta)
        plans_meta.add_index_row(meta, "00700-new-thing")
        text = (meta.worktree / plans_meta.INDEX_NAME).read_text()
        row = "- [00700: new thing](00700-new-thing/PLAN.md) - Not Started"
        assert row in text.splitlines()
        parsed = ReadmeIndex.parse(text)
        assert parsed.numbers() == frozenset({700})
        assert parsed.rows_for(700)[0].section == ReadmeSection.ACTIVE

    def test_the_seeded_index_is_one_plan_qa_reads(self, project: Path) -> None:
        meta = _meta_for(project)
        mount(meta)
        parsed = ReadmeIndex.parse((meta.worktree / plans_meta.INDEX_NAME).read_text())
        assert parsed.table_numbers == frozenset()
        assert "## Active Plans" in parsed.lines

    def test_rows_keep_arrival_order_inside_the_section(self, project: Path) -> None:
        meta = _meta_for(project)
        mount(meta)
        index = meta.worktree / plans_meta.INDEX_NAME
        index.write_text(index.read_text() + "\n## Completed\n\nSee Completed/README.md.\n")
        plans_meta.add_index_row(meta, "00700-first")
        plans_meta.add_index_row(meta, "00701-second")
        lines = index.read_text().splitlines()
        first = lines.index("- [00700: first](00700-first/PLAN.md) - Not Started")
        second = lines.index("- [00701: second](00701-second/PLAN.md) - Not Started")
        assert second == first + 1
        assert second < lines.index("## Completed")

    def test_a_folder_already_indexed_is_left_alone(self, project: Path) -> None:
        meta = _meta_for(project)
        mount(meta)
        plans_meta.add_index_row(meta, "00700-new-thing")
        before = (meta.worktree / plans_meta.INDEX_NAME).read_text()
        assert plans_meta.add_index_row(meta, "00700-new-thing") is False
        assert (meta.worktree / plans_meta.INDEX_NAME).read_text() == before

    def test_an_index_with_no_active_plans_table_gets_one(self, project: Path) -> None:
        meta = _meta_for(project)
        mount(meta)
        (meta.worktree / plans_meta.INDEX_NAME).write_text("# Plan Index\n")
        plans_meta.add_index_row(meta, "00700-new-thing")
        text = (meta.worktree / plans_meta.INDEX_NAME).read_text()
        assert "## Active Plans" in text
        assert "- [00700: new thing](00700-new-thing/PLAN.md) - Not Started" in text

    def test_a_name_that_is_not_a_plan_folder_is_refused(self, project: Path) -> None:
        meta = _meta_for(project)
        mount(meta)
        with pytest.raises(PlansError, match="not a plan folder name"):
            plans_meta.add_index_row(meta, "../escape")

    def test_mount_waits_for_the_plans_lock(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("claude_code_hooks_daemon.plans_meta._LOCK_WAIT_SECONDS", 0.2)
        meta = _meta_for(project)
        with (project / ".git" / "hooksdaemon-plans.lock").open("a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            with pytest.raises(PlansError, match="timed out waiting for the plans lock"):
                mount(meta)
        assert (
            _git(project, "rev-parse", "--verify", "--quiet", "plans", check=False).returncode == 1
        )

    def test_second_mount_changes_nothing(self, project: Path) -> None:
        meta = _meta_for(project)
        mount(meta)
        head = _git(project, "rev-parse", "plans").stdout
        report = mount(meta)
        assert report.created_branch is False
        assert report.created_worktree is False
        assert _git(project, "rev-parse", "plans").stdout == head

    def test_links_each_new_plan_folder_relatively(self, project: Path) -> None:
        meta = _meta_for(project)
        mount(meta)
        _new_plan(meta, "00002-new")
        report = mount(meta)
        link = project / "CLAUDE" / "Plan" / "00002-new"
        assert link.is_symlink()
        assert not link.readlink().is_absolute()
        assert (link / "PLAN.md").read_text().startswith("# Plan 00002")
        assert report.linked == ["00002-new"]

    def test_links_are_ignored_through_info_exclude_only(self, project: Path) -> None:
        meta = _meta_for(project)
        mount(meta)
        _new_plan(meta, "00002-new")
        mount(meta)
        assert _git(project, "status", "--porcelain").stdout == ""
        exclude = (project / ".git" / "info" / "exclude").read_text()
        assert "/CLAUDE/Plan/00002-new" in exclude.splitlines()
        assert "00002-new" not in (project / ".gitignore").read_text()

    def test_code_repo_cannot_stage_a_file_through_the_link(self, project: Path) -> None:
        meta = _meta_for(project)
        mount(meta)
        _new_plan(meta, "00002-new")
        mount(meta)
        result = _git(project, "add", "CLAUDE/Plan/00002-new/PLAN.md", check=False)
        assert result.returncode != 0
        assert "beyond a symbolic link" in result.stderr

    def test_old_plans_stay_tracked_and_untouched(self, project: Path) -> None:
        meta = _meta_for(project)
        mount(meta)
        _new_plan(meta, "00002-new")
        mount(meta)
        tracked = _git(project, "ls-files", "CLAUDE/Plan").stdout.split()
        assert tracked == ["CLAUDE/Plan/00001-old/PLAN.md"]
        assert not (project / "CLAUDE" / "Plan" / "00001-old").is_symlink()

    def test_removes_a_link_whose_target_is_gone(self, project: Path) -> None:
        meta = _meta_for(project)
        mount(meta)
        plan = _new_plan(meta, "00002-new")
        mount(meta)
        (plan / "PLAN.md").unlink()
        plan.rmdir()
        report = mount(meta)
        assert not (project / "CLAUDE" / "Plan" / "00002-new").is_symlink()
        assert report.unlinked == ["00002-new"]

    def test_refuses_to_shadow_a_real_tree_folder(self, project: Path) -> None:
        meta = _meta_for(project)
        mount(meta)
        _new_plan(meta, "00001-old")
        with pytest.raises(PlansError, match="00001-old"):
            mount(meta)

    def test_linked_worktree_gets_a_link_from_its_own_position(
        self, project: Path, tmp_path: Path
    ) -> None:
        meta = _meta_for(project)
        mount(meta)
        _new_plan(meta, "00002-new")
        linked = project / "untracked" / "worktrees" / "wt"
        _git(project, "worktree", "add", "--quiet", "-b", "wt", str(linked))
        linked_meta = _meta_for(linked)
        assert linked_meta.worktree == meta.worktree
        mount(linked_meta)
        link = linked / "CLAUDE" / "Plan" / "00002-new"
        assert (link / "PLAN.md").is_file()
        assert _git(linked, "status", "--porcelain").stdout == ""

    def test_installs_post_checkout_hook_that_exits_zero(self, project: Path) -> None:
        meta = _meta_for(project)
        report = mount(meta)
        hook = project / ".git" / "hooks" / "post-checkout"
        assert hook.is_file()
        assert os.access(hook, os.X_OK)
        assert report.hook == "installed"
        result = subprocess.run(
            [str(hook)], capture_output=True, text=True, timeout=git_setup_timeout(), cwd=project
        )
        assert result.returncode == 0

    def test_post_checkout_hook_runs_a_client_install_launcher(self, project: Path) -> None:
        mount(_meta_for(project))
        launcher = project / ".claude" / "hooks-daemon" / "bin" / "hooks-daemon"
        launcher.parent.mkdir(parents=True)
        launcher.write_text('#!/bin/sh\necho "$@" > "$PWD/launcher-ran"\n')
        launcher.chmod(0o755)
        hook = project / ".git" / "hooks" / "post-checkout"
        subprocess.run([str(hook)], check=True, timeout=git_setup_timeout(), cwd=project)
        assert (project / "launcher-ran").read_text().startswith("plans mount ")

    def test_post_checkout_hook_chains_an_existing_hook(self, project: Path) -> None:
        hooks = project / ".git" / "hooks"
        hooks.mkdir(exist_ok=True)
        existing = hooks / "post-checkout"
        existing.write_text('#!/bin/sh\ntouch "$PWD/chained-ran"\n')
        existing.chmod(0o755)
        mount(_meta_for(project))
        assert (hooks / "post-checkout.local").is_file()
        subprocess.run([str(existing)], check=True, timeout=git_setup_timeout(), cwd=project)
        assert (project / "chained-ran").is_file()

    def test_second_mount_does_not_chain_the_hook_into_itself(self, project: Path) -> None:
        meta = _meta_for(project)
        mount(meta)
        report = mount(meta)
        assert report.hook == "present"
        assert not (project / ".git" / "hooks" / "post-checkout.local").exists()

    def test_fetches_an_existing_remote_plans_branch(
        self, remote_project: Path, tmp_path: Path
    ) -> None:
        first = _meta_for(remote_project)
        mount(first)
        _new_plan(first, "00002-new")
        commit_plans(first, [first.worktree / "00002-new"], "Plan 00002: create")
        push_plans(first)
        clone = _second_clone(remote_project, tmp_path)
        second = _meta_for(clone)
        report = mount(second)
        assert report.created_branch is False
        assert (second.worktree / "00002-new" / "PLAN.md").is_file()
        assert (clone / "CLAUDE" / "Plan" / "00002-new").is_symlink()


class TestCommit:
    def test_commits_the_named_paths_on_plans(self, project: Path) -> None:
        meta = _meta_for(project)
        mount(meta)
        plan = _new_plan(meta, "00002-new")
        sha = commit_plans(meta, [plan], "Plan 00002: create")
        assert sha is not None
        assert _git(project, "log", "-1", "--format=%s", "plans").stdout.strip() == (
            "Plan 00002: create"
        )
        assert _git(project, "log", "-1", "--format=%s", "main").stdout.strip() == "init"

    def test_nothing_to_commit_returns_none(self, project: Path) -> None:
        meta = _meta_for(project)
        mount(meta)
        assert commit_plans(meta, [meta.worktree / plans_meta.INDEX_NAME], "no change") is None

    def test_accepts_a_path_written_through_the_link(self, project: Path) -> None:
        meta = _meta_for(project)
        mount(meta)
        _new_plan(meta, "00002-new")
        mount(meta)
        through_link = project / "CLAUDE" / "Plan" / "00002-new"
        assert commit_plans(meta, [through_link], "Plan 00002: create") is not None

    def test_rejects_a_path_outside_the_meta_worktree(self, project: Path) -> None:
        meta = _meta_for(project)
        mount(meta)
        with pytest.raises(PlansError, match="outside"):
            commit_plans(meta, [project / "CLAUDE" / "Plan" / "00001-old"], "bad")

    def test_leaves_other_paths_uncommitted(self, project: Path) -> None:
        meta = _meta_for(project)
        mount(meta)
        first = _new_plan(meta, "00002-one")
        _new_plan(meta, "00003-two")
        commit_plans(meta, [first], "Plan 00002: create")
        assert "00003-two" in _git(meta.worktree, "status", "--porcelain").stdout

    def test_concurrent_commits_all_succeed(self, project: Path) -> None:
        meta = _meta_for(project)
        mount(meta)
        folders = [_new_plan(meta, f"0000{n}-plan") for n in range(2, 8)]
        before = int(_git(project, "rev-list", "--count", "plans").stdout)
        failures: list[BaseException] = []

        def run(folder: Path) -> None:
            try:
                commit_plans(meta, [folder], f"commit {folder.name}")
            except PlansError as exc:
                failures.append(exc)

        threads = [threading.Thread(target=run, args=(folder,)) for folder in folders]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert failures == []
        assert _git(meta.worktree, "status", "--porcelain").stdout == ""
        after = int(_git(project, "rev-list", "--count", "plans").stdout)
        assert after == before + len(folders)


class TestPush:
    def test_without_a_remote_reports_and_succeeds(self, project: Path) -> None:
        meta = _meta_for(project)
        mount(meta)
        report = push_plans(meta)
        assert report.pushed is False
        assert "no remote" in report.note

    def test_first_push_publishes_the_branch(self, remote_project: Path) -> None:
        meta = _meta_for(remote_project)
        mount(meta)
        report = push_plans(meta)
        assert report.pushed is True
        heads = _git(remote_project, "ls-remote", "--heads", "origin", "plans").stdout
        assert "refs/heads/plans" in heads

    def test_merges_a_diverged_remote_and_pushes(
        self, remote_project: Path, tmp_path: Path
    ) -> None:
        first = _meta_for(remote_project)
        mount(first)
        push_plans(first)
        clone = _second_clone(remote_project, tmp_path)
        second = _meta_for(clone)
        mount(second)
        _new_plan(first, "00002-from-a")
        commit_plans(first, [first.worktree / "00002-from-a"], "Plan 00002: a")
        _new_plan(second, "00003-from-b")
        commit_plans(second, [second.worktree / "00003-from-b"], "Plan 00003: b")
        push_plans(first)
        report = push_plans(second)
        assert report.merged is True
        assert report.pushed is True
        assert (second.worktree / "00002-from-a" / "PLAN.md").is_file()
        assert (second.worktree / "00003-from-b" / "PLAN.md").is_file()
        assert _git(second.worktree, "status", "--porcelain").stdout == ""
        parents = _git(clone, "log", "-1", "--format=%P", "plans").stdout.split()
        assert len(parents) == 2
        assert (clone / "CLAUDE" / "Plan" / "00002-from-a").is_symlink()

    def test_two_clones_mounting_before_either_pushes_share_one_root(
        self, remote_project: Path, tmp_path: Path
    ) -> None:
        first = _meta_for(remote_project)
        mount(first)
        clone = _second_clone(remote_project, tmp_path)
        second = _meta_for(clone)
        mount(second)
        root_a = _git(remote_project, "rev-list", "--max-parents=0", "plans").stdout
        root_b = _git(clone, "rev-list", "--max-parents=0", "plans").stdout
        assert root_a == root_b
        _new_plan(first, "00002-from-a")
        commit_plans(first, [first.worktree / "00002-from-a"], "Plan 00002: a")
        _new_plan(second, "00003-from-b")
        commit_plans(second, [second.worktree / "00003-from-b"], "Plan 00003: b")
        push_plans(first)
        report = push_plans(second)
        assert report.merged is True
        assert (second.worktree / "00002-from-a" / "PLAN.md").is_file()

    def test_unrelated_remote_history_is_reported_as_such(self, remote_project: Path) -> None:
        meta = _meta_for(remote_project)
        mount(meta)
        empty = _git(remote_project, "hash-object", "-t", "tree", "-w", os.devnull).stdout.strip()
        stranger = _git(remote_project, "commit-tree", empty, "-m", "stranger").stdout.strip()
        _git(remote_project, "push", "--quiet", "origin", f"{stranger}:refs/heads/plans")
        with pytest.raises(PlansError, match="unrelated histor"):
            push_plans(meta)

    def test_old_git_without_merge_tree_write_tree_fails_fast(
        self, remote_project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        first = _meta_for(remote_project)
        mount(first)
        push_plans(first)
        clone = _second_clone(remote_project, tmp_path)
        second = _meta_for(clone)
        mount(second)
        _new_plan(first, "00002-from-a")
        commit_plans(first, [first.worktree / "00002-from-a"], "Plan 00002: a")
        _new_plan(second, "00003-from-b")
        commit_plans(second, [second.worktree / "00003-from-b"], "Plan 00003: b")
        push_plans(first)
        head = _git(second.worktree, "rev-parse", "HEAD").stdout
        real_run_git = plans_meta.run_git

        def old_git(
            cwd: Path, *args: str, timeout: float = 60, env: Mapping[str, str] | None = None
        ) -> subprocess.CompletedProcess[str]:
            if "merge-tree" in args:
                return subprocess.CompletedProcess(
                    args, 129, "", "error: unknown option `write-tree'"
                )
            return real_run_git(cwd, *args, timeout=timeout, env=env)

        monkeypatch.setattr(plans_meta, "run_git", old_git)
        with pytest.raises(PlansError, match="2.38"):
            push_plans(second)
        assert _git(second.worktree, "rev-parse", "HEAD").stdout == head

    def test_conflict_aborts_leaving_the_worktree_untouched(
        self, remote_project: Path, tmp_path: Path
    ) -> None:
        first = _meta_for(remote_project)
        mount(first)
        plan_a = _new_plan(first, "00002-shared", "base")
        commit_plans(first, [plan_a], "Plan 00002: create")
        push_plans(first)
        clone = _second_clone(remote_project, tmp_path)
        second = _meta_for(clone)
        mount(second)
        (first.worktree / "00002-shared" / "PLAN.md").write_text("# Plan 00002\nside A\n")
        commit_plans(first, [first.worktree / "00002-shared"], "A edits")
        push_plans(first)
        (second.worktree / "00002-shared" / "PLAN.md").write_text("# Plan 00002\nside B\n")
        commit_plans(second, [second.worktree / "00002-shared"], "B edits")
        head = _git(second.worktree, "rev-parse", "HEAD").stdout
        with pytest.raises(PlansError, match="00002-shared/PLAN.md"):
            push_plans(second)
        assert _git(second.worktree, "rev-parse", "HEAD").stdout == head
        assert _git(second.worktree, "status", "--porcelain").stdout == ""
        git_dir = Path(_git(second.worktree, "rev-parse", "--absolute-git-dir").stdout.strip())
        assert not (git_dir / "MERGE_HEAD").exists()
        assert (second.worktree / "00002-shared" / "PLAN.md").read_text().endswith("side B\n")

    def test_union_merges_appended_index_rows(self, remote_project: Path, tmp_path: Path) -> None:
        first = _meta_for(remote_project)
        mount(first)
        push_plans(first)
        clone = _second_clone(remote_project, tmp_path)
        second = _meta_for(clone)
        mount(second)
        for meta, row in ((first, "| 00002 | a |\n"), (second, "| 00003 | b |\n")):
            index = meta.worktree / plans_meta.INDEX_NAME
            index.write_text(index.read_text() + row)
            commit_plans(meta, [index], f"row {row.strip()}")
        push_plans(first)
        push_plans(second)
        text = (second.worktree / plans_meta.INDEX_NAME).read_text()
        assert "| 00002 | a |" in text
        assert "| 00003 | b |" in text


class TestNumbering:
    def test_counts_plans_in_the_meta_worktree(self, project: Path) -> None:
        meta = _meta_for(project)
        mount(meta)
        _new_plan(meta, "00007-seven")
        assert meta_highest_number(meta) == 7

    def test_counts_archived_plans_in_the_meta_worktree(self, project: Path) -> None:
        meta = _meta_for(project)
        mount(meta)
        archived = meta.worktree / "Completed" / "00009-nine"
        archived.mkdir(parents=True)
        (archived / "PLAN.md").write_text("# Plan 00009: nine\n")
        assert meta_highest_number(meta) == 9

    def test_counts_plans_only_on_origin_plans(self, remote_project: Path, tmp_path: Path) -> None:
        first = _meta_for(remote_project)
        mount(first)
        _new_plan(first, "00012-twelve")
        commit_plans(first, [first.worktree / "00012-twelve"], "Plan 00012")
        push_plans(first)
        clone = _second_clone(remote_project, tmp_path)
        assert meta_highest_number(_meta_for(clone)) == 12

    def test_is_zero_before_the_branch_exists(self, project: Path) -> None:
        assert meta_highest_number(_meta_for(project)) == 0

    def test_is_zero_in_tree_mode(self, project: Path) -> None:
        tree = PlansMeta.from_config(project, PlanWorkflowConfig())
        assert meta_highest_number(tree) == 0


class TestFind:
    def test_finds_meta_plans_labelled_plans(self, project: Path) -> None:
        meta = _meta_for(project)
        mount(meta)
        _new_plan(meta, "00002-new")
        matches = find_meta_plans(meta, "new")
        assert [(m.number, m.store) for m in matches] == [(2, "plans")]
        assert matches[0].status == "Not Started"

    def test_falls_back_to_origin_plans_without_a_worktree(
        self, remote_project: Path, tmp_path: Path
    ) -> None:
        first = _meta_for(remote_project)
        mount(first)
        _new_plan(first, "00002-new")
        commit_plans(first, [first.worktree / "00002-new"], "Plan 00002")
        push_plans(first)
        clone = _second_clone(remote_project, tmp_path)
        _git(clone, "fetch", "--quiet", "origin", "plans")
        matches = find_meta_plans(_meta_for(clone), "")
        assert [(m.number, m.store) for m in matches] == [(2, "plans")]

    def test_tree_mode_finds_nothing(self, project: Path) -> None:
        tree = PlansMeta.from_config(project, PlanWorkflowConfig())
        assert find_meta_plans(tree, "") == []


class TestFailuresAreLogged:
    def test_find_in_a_bad_ref_logs_a_warning(
        self, project: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING):
            assert find_plans_in_ref(project, "refs/heads/nope", "x", store="plans") == []
        assert "refs/heads/nope" in caplog.text

    def test_unreadable_ref_listing_logs_a_warning(
        self, project: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        meta = _meta_for(project)
        mount(meta)
        real = plans_meta.run_git

        def failing(
            cwd: Path, *args: str, timeout: float = 30.0
        ) -> subprocess.CompletedProcess[str]:
            if args and args[0] == "ls-tree":
                return subprocess.CompletedProcess(args, 128, "", "broken tree")
            return real(cwd, *args, timeout=timeout)

        monkeypatch.setattr(plans_meta, "run_git", failing)
        with caplog.at_level(logging.WARNING):
            assert plans_meta._ref_highest(meta, "refs/heads/plans") == 0
        assert "broken tree" in caplog.text


class TestHookSafety:
    def test_an_existing_chained_hook_is_never_overwritten(self, project: Path) -> None:
        hooks = project / ".git" / "hooks"
        hooks.mkdir(exist_ok=True)
        (hooks / "post-checkout").write_text("#!/bin/sh\necho user\n")
        (hooks / "post-checkout.local").write_text("#!/bin/sh\necho precious\n")
        report = mount(_meta_for(project))
        assert report.hook == "manual"
        assert (hooks / "post-checkout.local").read_text().endswith("echo precious\n")
        assert (hooks / "post-checkout").read_text().endswith("echo user\n")

    def test_a_global_hooks_path_is_left_alone(self, project: Path, tmp_path: Path) -> None:
        shared = tmp_path / "shared-hooks"
        shared.mkdir()
        _git(project, "config", "core.hooksPath", str(shared))
        report = mount(_meta_for(project))
        assert report.hook == "manual"
        assert list(shared.iterdir()) == []


class TestEnsureWorktree:
    """The meta worktree is recognised by its own top level, not by sitting inside the repo."""

    def test_a_non_empty_leftover_directory_is_refused(self, project: Path) -> None:
        meta = _meta_for(project)
        meta.worktree.mkdir(parents=True)
        (meta.worktree / "stray.txt").write_text("not a worktree\n")
        with pytest.raises(PlansError, match="not the plans worktree"):
            mount(meta)
        assert (meta.worktree / "stray.txt").exists()

    def test_an_empty_leftover_directory_becomes_the_worktree(self, project: Path) -> None:
        meta = _meta_for(project)
        meta.worktree.mkdir(parents=True)
        report = mount(meta)
        assert report.created_worktree is True
        assert (meta.worktree / plans_meta.INDEX_NAME).is_file()

    def test_a_deleted_but_still_registered_worktree_is_recreated(self, project: Path) -> None:
        meta = _meta_for(project)
        mount(meta)
        shutil.rmtree(meta.worktree.parent)
        report = mount(meta)
        assert report.created_worktree is True
        assert (meta.worktree / plans_meta.INDEX_NAME).is_file()
        assert _git(meta.worktree, "rev-parse", "--show-toplevel").stdout.strip() == str(
            meta.worktree.resolve()
        )

    def test_a_deleted_then_recreated_empty_directory_is_repaired(self, project: Path) -> None:
        meta = _meta_for(project)
        mount(meta)
        shutil.rmtree(meta.worktree)
        meta.worktree.mkdir()
        report = mount(meta)
        assert report.created_worktree is True
        assert (meta.worktree / plans_meta.INDEX_NAME).is_file()

    def test_a_healthy_worktree_is_left_alone(self, project: Path) -> None:
        meta = _meta_for(project)
        mount(meta)
        assert mount(meta).created_worktree is False


class TestMountRunsUnderTheLock:
    def test_links_exclude_and_hook_are_written_while_the_lock_is_held(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        meta = _meta_for(project)
        held: dict[str, bool] = {}

        def probe(name: str, real: Callable[..., Any]) -> Callable[..., Any]:
            def wrapper(arg: PlansMeta, *rest: Any) -> Any:
                with (project / ".git" / "hooksdaemon-plans.lock").open("a") as handle:
                    try:
                        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        held[name] = True
                    else:
                        held[name] = False
                        fcntl.flock(handle, fcntl.LOCK_UN)
                return real(arg, *rest)

            return wrapper

        for name in ("_ensure_worktree_ignored", "_sync_links", "_install_hook"):
            monkeypatch.setattr(plans_meta, name, probe(name, getattr(plans_meta, name)))
        mount(meta)
        assert held == {
            "_ensure_worktree_ignored": True,
            "_sync_links": True,
            "_install_hook": True,
        }

    def test_a_link_created_by_a_racing_mount_is_accepted(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        meta = _meta_for(project)
        mount(meta)
        _new_plan(meta, "00002-raced")
        real = Path.symlink_to

        def racing(self: Path, target: str, target_is_directory: bool = False) -> None:
            real(self, target, target_is_directory)
            raise FileExistsError(str(self))

        monkeypatch.setattr(Path, "symlink_to", racing)
        mount(meta)
        assert (project / "CLAUDE" / "Plan" / "00002-raced").is_symlink()

    def test_a_wrong_link_that_appears_meanwhile_still_fails(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        meta = _meta_for(project)
        mount(meta)
        _new_plan(meta, "00002-raced")

        real = Path.symlink_to

        def racing(self: Path, target: str, target_is_directory: bool = False) -> None:
            real(self, "elsewhere", target_is_directory)
            raise FileExistsError(str(self))

        monkeypatch.setattr(Path, "symlink_to", racing)
        with pytest.raises(FileExistsError):
            mount(meta)

    def test_exclude_file_is_replaced_atomically(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        meta = _meta_for(project)
        mount(meta)
        _new_plan(meta, "00002-linked")
        replaced: list[str] = []
        real_replace = os.replace

        def recording(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
            replaced.append(str(dst))
            real_replace(src, dst)

        monkeypatch.setattr(os, "replace", recording)
        mount(meta)
        exclude = project / ".git" / "info" / "exclude"
        assert str(exclude) in replaced
        assert "/CLAUDE/Plan/00002-linked" in exclude.read_text().splitlines()
        assert [p.name for p in exclude.parent.iterdir()] == ["exclude"]


class TestScaledTimeouts:
    def test_slow_git_calls_get_the_scaled_ceilings(
        self, remote_project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        first = _meta_for(remote_project)
        mount(first)
        push_plans(first)
        clone = _second_clone(remote_project, tmp_path)
        second = _meta_for(clone)

        seen: dict[str, float] = {}
        real_run_git = plans_meta.run_git

        def recording(
            cwd: Path, *args: str, timeout: float = 60, env: Mapping[str, str] | None = None
        ) -> subprocess.CompletedProcess[str]:
            seen[" ".join(args[:2]) if args[0] == "worktree" else args[0]] = timeout
            return real_run_git(cwd, *args, timeout=timeout, env=env)

        monkeypatch.setattr(plans_meta, "run_git", recording)
        monkeypatch.setattr(plans_meta, "scaled_timeout", lambda base, ceiling: ceiling)
        mount(second)
        _new_plan(first, "00002-from-a")
        commit_plans(first, [first.worktree / "00002-from-a"], "Plan 00002: a")
        push_plans(first)
        push_plans(second)

        assert seen["worktree add"] == Timeout.GIT_WORKTREE_ADD_MAX
        assert seen["ls-remote"] == Timeout.GIT_FETCH_SESSION_MAX
        assert seen["fetch"] == Timeout.GIT_FETCH_SESSION_MAX
        assert seen["merge"] == Timeout.GIT_WORKTREE_ADD_MAX


class TestPushRejection:
    @staticmethod
    def _install_hook(origin: Path, rejections: int) -> None:
        hook = origin / "hooks" / "pre-receive"
        counter = origin / "rejections-left"
        counter.write_text(f"{rejections}\n")
        hook.write_text(
            "#!/bin/sh\n"
            f'left=$(cat "{counter}")\n'
            'if [ "$left" -gt 0 ]; then\n'
            f'    echo $((left - 1)) > "{counter}"\n'
            "    echo refused >&2\n"
            "    exit 1\n"
            "fi\n"
            "exit 0\n"
        )
        hook.chmod(0o755)

    def test_a_rejected_push_is_retried_and_then_succeeds(
        self, remote_project: Path, tmp_path: Path
    ) -> None:
        self._install_hook(tmp_path / "origin.git", 1)
        meta = _meta_for(remote_project)
        mount(meta)
        report = push_plans(meta)
        assert report.pushed is True
        assert (tmp_path / "origin.git" / "rejections-left").read_text().strip() == "0"

    def test_failure_after_every_attempt_is_rejected(
        self, remote_project: Path, tmp_path: Path
    ) -> None:
        self._install_hook(tmp_path / "origin.git", 99)
        meta = _meta_for(remote_project)
        mount(meta)
        with pytest.raises(PlansError, match="rejected 3 times"):
            push_plans(meta)
        assert (tmp_path / "origin.git" / "rejections-left").read_text().strip() == "96"

    def test_a_non_rejection_failure_is_reported_at_once(
        self, remote_project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        meta = _meta_for(remote_project)
        mount(meta)
        real = plans_meta.run_git

        def failing(
            cwd: Path, *args: str, timeout: float = 60, env: Mapping[str, str] | None = None
        ) -> subprocess.CompletedProcess[str]:
            if args[0] == "push":
                return subprocess.CompletedProcess(args, 128, "", "fatal: unable to access")
            return real(cwd, *args, timeout=timeout, env=env)

        monkeypatch.setattr(plans_meta, "run_git", failing)
        with pytest.raises(PlansError, match="git push failed: fatal: unable to access"):
            push_plans(meta)


class TestMetaBranchName:
    @pytest.mark.parametrize("name", ["-x", "--orphan", "a..b", "a b", "@{-1}", "x.lock"])
    def test_a_bad_branch_name_is_rejected(self, project: Path, name: str) -> None:
        config = PlanWorkflowConfig.model_validate({"storage": "hybrid", "meta_branch": name})
        with pytest.raises(PlansError, match="meta_branch"):
            PlansMeta.from_config(project, config)

    def test_a_namespaced_branch_name_is_accepted(self, project: Path) -> None:
        config = PlanWorkflowConfig.model_validate(
            {"storage": "hybrid", "meta_branch": "meta/plans"}
        )
        assert PlansMeta.from_config(project, config).branch == "meta/plans"

    def test_tree_mode_does_not_validate_or_run_git(self, tmp_path: Path) -> None:
        config = PlanWorkflowConfig.model_validate({"meta_branch": "-x"})
        assert PlansMeta.from_config(tmp_path / "nowhere", config).enabled is False
