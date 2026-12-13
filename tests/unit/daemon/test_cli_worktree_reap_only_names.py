"""`--only` accepts the directory name AND the branch name of a worktree (Plan 00665 B689, N913)."""

from __future__ import annotations

import pytest
from tests.unit.daemon.test_cli_worktree_reap import (
    _UNTRACKED_ROOT_LISTING,
    _args,
    _FakeGit,
    _reap,
)

from claude_code_hooks_daemon.core.worktree_paths import only_names_of

pytestmark = pytest.mark.usefixtures("default_branch_is_main", "listed_paths_exist")


def test_only_names_of_gives_directory_then_branch() -> None:
    assert only_names_of("plan650-t12", "wip/plan650") == ("plan650-t12", "wip/plan650")
    assert only_names_of("agent-x", None) == ("agent-x",)
    assert only_names_of("same", "same") == ("same",)


def test_only_accepts_the_branch_name_of_a_worktree() -> None:
    git = _FakeGit(_UNTRACKED_ROOT_LISTING)
    _reap(_args(reap=True, only=["wip/renamed-branch"]), run_fn=git)
    removed = [call for call in git.mutations if call[:2] == ("worktree", "remove")]
    assert len(removed) == 1


def test_only_still_accepts_the_directory_name() -> None:
    git = _FakeGit(_UNTRACKED_ROOT_LISTING)
    _reap(_args(reap=True, only=["agent-clean-1"]), run_fn=git)
    assert [c for c in git.mutations if c[:2] == ("worktree", "remove")]


def test_an_unknown_name_still_matches_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    git = _FakeGit(_UNTRACKED_ROOT_LISTING)
    assert _reap(_args(reap=True, only=["nope"]), run_fn=git) != 0
    assert git.mutations == []
