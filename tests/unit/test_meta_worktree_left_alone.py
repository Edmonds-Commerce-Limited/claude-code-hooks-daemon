"""Worktree tooling that acts reads the meta worktree as plan state and leaves it alone.

Plan 00649, Task 2.2 (review finding 4). ``classify_listing`` is the one listing the
reaping, judging, stale-checkout, cleanup, evacuation, inventory and prune modules read;
the two modules that parse the porcelain listing themselves are tested here directly.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.branch_cleanup import linked_worktree_classified
from claude_code_hooks_daemon.core.worktree_reaping import (
    _classify_listing_output,
    _worktree_entries,
)
from claude_code_hooks_daemon.daemon.worktree_evacuate import EvacuateSeams, _precondition_refusal
from claude_code_hooks_daemon.handlers.worktree_remove.worktree_remove_handler import (
    WorktreeRemoveHandler,
    _Clock,
)
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.utils.stale_checkouts import _list_classified
from claude_code_hooks_daemon.utils.worktree_seed_apply import (
    SeedApplyRefused,
    seed_existing_worktree,
)
from tests.support.git_fixtures import git_setup_timeout


def git(cwd: Path, *args: str) -> None:
    """Run git in ``cwd`` and fail loudly."""
    subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, timeout=git_setup_timeout()
    )


@pytest.fixture
def hybrid_repo(tmp_git_repo: Path) -> tuple[Path, Path, Path]:
    """A repo in hybrid storage with a code worktree and a meta worktree on `plans`."""
    config = tmp_git_repo / ".claude" / "hooks-daemon.yaml"
    config.parent.mkdir(parents=True)
    # The meta worktree is put under a reaped directory so the test proves the exclusion.
    config.write_text(
        "version: '2.0'\nplan_workflow:\n  storage: hybrid\n"
        "  meta_worktree: untracked/worktrees/plan-meta\n"
    )
    code = tmp_git_repo / "untracked" / "worktrees" / "wt"
    meta = tmp_git_repo / "untracked" / "worktrees" / "plan-meta"
    git(tmp_git_repo, "worktree", "add", "-b", "feature", str(code))
    git(tmp_git_repo, "worktree", "add", "-b", "plans", str(meta))
    return tmp_git_repo, code, meta


def test_cleanup_listing_leaves_the_meta_worktree_out(
    hybrid_repo: tuple[Path, Path, Path],
) -> None:
    main, _code, _meta = hybrid_repo
    assert set(linked_worktree_classified(main)) == {"feature"}


def test_reaping_entries_leave_the_meta_worktree_out(
    hybrid_repo: tuple[Path, Path, Path],
) -> None:
    main, code, meta = hybrid_repo
    listing = run_git(main, "worktree", "list", "--porcelain")
    classified = _classify_listing_output(main, listing, run_git)
    assert classified is not None
    paths = {entry.path for entry in _worktree_entries(classified, main)}
    assert paths == {code}
    assert meta not in paths


def test_stale_checkout_listing_leaves_the_meta_worktree_out(
    hybrid_repo: tuple[Path, Path, Path],
) -> None:
    main, code, _meta = hybrid_repo
    assert {item.record.path for item in _list_classified(main, run_git)} == {main, code}


def test_evacuation_refuses_the_meta_worktree(hybrid_repo: tuple[Path, Path, Path]) -> None:
    main, _code, meta = hybrid_repo
    refusal, _relative = _precondition_refusal(main, meta, EvacuateSeams())
    assert "not one registered linked worktree" in refusal


def test_worktree_remove_handler_keeps_the_meta_worktree(
    hybrid_repo: tuple[Path, Path, Path],
) -> None:
    main, _code, meta = hybrid_repo
    WorktreeRemoveHandler()._remove(main, meta, _Clock())
    assert meta.is_dir()
    branches = subprocess.run(
        ["git", "branch", "--list", "plans"],
        cwd=main,
        capture_output=True,
        text=True,
        timeout=git_setup_timeout(),
    ).stdout
    assert "plans" in branches


def test_seeding_refuses_the_meta_worktree(hybrid_repo: tuple[Path, Path, Path]) -> None:
    main, _code, meta = hybrid_repo
    with pytest.raises(SeedApplyRefused, match="meta worktree"):
        seed_existing_worktree(meta, project_root=main)
