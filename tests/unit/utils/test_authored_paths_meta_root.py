"""Hybrid plan storage: the meta worktree is a second allowed root (Plan 00649).

A mounted plan folder is a symlink in ``CLAUDE/Plan`` pointing into the meta
worktree, which sits under the MAIN checkout. From the main checkout and from
every linked worktree that link resolves outside the checkout, so containment
used to answer None and plan QA silently skipped the folder.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import PlanWorkflowQaConfig
from claude_code_hooks_daemon.plan_qa.context import _tree_and_readme
from claude_code_hooks_daemon.plan_qa.model import PlanTree
from claude_code_hooks_daemon.utils.authored_paths import contained_authored_path
from claude_code_hooks_daemon.utils.git_repo import meta_worktree_for_checkout
from tests.support.git_fixtures import git_setup_timeout

FOLDER = "00001-mounted-plan"


def git(cwd: Path, *args: str) -> None:
    """Run git in ``cwd`` and fail loudly."""
    subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, timeout=git_setup_timeout()
    )


def _write_config(main: Path, storage: str) -> None:
    config = main / ".claude" / "hooks-daemon.yaml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(
        f"version: '2.0'\nplan_workflow:\n  storage: {storage}\n"
        "  meta_worktree: untracked/worktrees/plan-meta\n"
    )


def _mount(checkout: Path, meta: Path) -> Path:
    """Link the meta worktree's plan folder into ``checkout``'s plan directory."""
    plan_dir = checkout / "CLAUDE" / "Plan"
    plan_dir.mkdir(parents=True, exist_ok=True)
    link = plan_dir / FOLDER
    link.symlink_to(meta / FOLDER)
    return link


def _build(tmp_git_repo: Path, storage: str) -> tuple[Path, Path, Path]:
    main = tmp_git_repo
    _write_config(main, storage)
    meta = main / "untracked" / "worktrees" / "plan-meta"
    linked = main / "untracked" / "worktrees" / "wt"
    git(main, "worktree", "add", "-b", "plans", str(meta))
    git(main, "worktree", "add", "-b", "feature", str(linked))
    (meta / FOLDER).mkdir()
    (meta / FOLDER / "PLAN.md").write_text("# Plan 00001: Mounted\n")
    _mount(main, meta)
    _mount(linked, meta)
    return main, linked, meta


@pytest.mark.parametrize("which", ["main", "linked"])
def test_hybrid_accepts_the_meta_worktree_as_a_second_root(tmp_git_repo: Path, which: str) -> None:
    main, linked, _meta = _build(tmp_git_repo, "hybrid")
    checkout = main if which == "main" else linked
    plan_dir = checkout / "CLAUDE" / "Plan"
    resolved = contained_authored_path(plan_dir, f"{FOLDER}/PLAN.md", within=checkout)
    assert resolved == plan_dir / FOLDER / "PLAN.md"


def test_tree_storage_keeps_todays_containment(tmp_git_repo: Path) -> None:
    # The linked worktree is where a link into the meta worktree leaves the checkout.
    _main, linked, _meta = _build(tmp_git_repo, "tree")
    plan_dir = linked / "CLAUDE" / "Plan"
    assert contained_authored_path(plan_dir, f"{FOLDER}/PLAN.md", within=linked) is None


def test_hybrid_still_refuses_a_path_outside_both_roots(tmp_git_repo: Path) -> None:
    _main, linked, _meta = _build(tmp_git_repo, "hybrid")
    outside = tmp_git_repo.parent / "elsewhere.txt"
    outside.write_text("x")
    (linked / "CLAUDE" / "Plan" / "escape.md").symlink_to(outside)
    plan_dir = linked / "CLAUDE" / "Plan"
    assert contained_authored_path(plan_dir, "escape.md", within=linked) is None
    assert contained_authored_path(plan_dir, "../../../elsewhere.txt", within=linked) is None


def test_meta_worktree_for_checkout_from_a_linked_worktree(tmp_git_repo: Path) -> None:
    main, linked, meta = _build(tmp_git_repo, "hybrid")
    found = meta_worktree_for_checkout(linked)
    assert found == meta.resolve()
    assert meta_worktree_for_checkout(main) == found


def test_meta_worktree_for_checkout_is_none_in_tree_storage(tmp_git_repo: Path) -> None:
    main, linked, _meta = _build(tmp_git_repo, "tree")
    assert meta_worktree_for_checkout(main) is None
    assert meta_worktree_for_checkout(linked) is None


@pytest.mark.parametrize("which", ["main", "linked"])
def test_tree_side_plan_qa_skips_mounted_folders_in_hybrid(tmp_git_repo: Path, which: str) -> None:
    main, linked, _meta = _build(tmp_git_repo, "hybrid")
    checkout = main if which == "main" else linked
    real = checkout / "CLAUDE" / "Plan" / "00002-real"
    real.mkdir()
    (real / "PLAN.md").write_text("# Plan 00002: Real\n")
    tree, _readme = _tree_and_readme(checkout, "CLAUDE/Plan", PlanWorkflowQaConfig())
    assert [folder.name for folder in tree.folders] == ["00002-real"]
    assert tree.stray_files == ()


def test_tree_storage_scan_still_follows_the_links(tmp_git_repo: Path) -> None:
    main, _linked, _meta = _build(tmp_git_repo, "tree")
    tree, _readme = _tree_and_readme(main, "CLAUDE/Plan", PlanWorkflowQaConfig())
    assert [folder.name for folder in tree.folders] == [FOLDER]


def test_meta_side_plan_qa_reads_the_meta_worktree_root(tmp_git_repo: Path) -> None:
    _main, _linked, meta = _build(tmp_git_repo, "hybrid")
    tree = PlanTree.scan(meta)
    assert [folder.name for folder in tree.folders] == [FOLDER]
