"""A worktree kept over a commit only its own record holds names what clears it (GitHub #1131).

A worktree made for one branch and reused for a second keeps the first branch's commits in
its HEAD reflog. When the first branch was voted out, every commit up to the judged tip is
settled; one made after it is not, and keeps the worktree on every plain route. The keep
line then says how to hold the commit, and names the whole reap, which pins it for 14 days.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.branch_cleanup import _remove_worktree
from claude_code_hooks_daemon.core.worktree_reaping import (
    MINIMUM_AGE_SECONDS,
    WorktreeState,
    reap_problems,
    reap_worktree,
)
from claude_code_hooks_daemon.core.worktree_side import own_record_way_out
from claude_code_hooks_daemon.handlers.worktree_remove.worktree_remove_handler import (
    WorktreeRemoveHandler,
)
from claude_code_hooks_daemon.utils.cli_command import whole_reap_command

_NAME = "agent-reused"
_WHOLE = whole_reap_command(_NAME)


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    _git(tmp_path, "init", "-q", "-b", "main", str(root))
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _git(root, "config", "commit.gpgsign", "false")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    return root


@pytest.fixture
def reused(repo: Path) -> tuple[Path, str, str]:
    """A worktree now on ``topic-b``; with the judged tip of ``topic-a`` and one commit after it."""
    tree = repo.parent / _NAME
    _git(repo, "worktree", "add", "-q", "-b", "topic-a", str(tree), "main")
    (tree / "a").write_text("a\n", encoding="utf-8")
    _git(tree, "add", "a")
    _git(tree, "commit", "-q", "-m", "judged")
    judged = _git(tree, "rev-parse", "HEAD")
    (tree / "a").write_text("later\n", encoding="utf-8")
    _git(tree, "commit", "-q", "-a", "-m", "after the vote")
    later = _git(tree, "rev-parse", "HEAD")
    _git(tree, "checkout", "-q", "-b", "topic-b", "main")
    _git(repo, "update-ref", "-d", "refs/heads/topic-a")
    return tree, judged, later


def _state(tree: Path, *, branch: str | None = "topic-b", reflog: str = "") -> WorktreeState:
    return WorktreeState(
        name=tree.name,
        path=tree,
        branch=branch,
        uncommitted_paths=(),
        commits_ahead_of_base=0,
        unlanded_patches=0,
        live_process_pids=(),
        age_seconds=MINIMUM_AGE_SECONDS + 1,
        reflog_unheld=reflog,
    )


def _reap(repo: Path, tree: Path) -> str:
    outcome = reap_worktree(repo, _state(tree), blockers_fn=lambda _path: ())
    assert not outcome.removed
    return outcome.detail


def _plain(repo: Path, tree: Path) -> str:
    return _remove_worktree(repo, tree) or ""


@pytest.mark.parametrize("route", [_reap, _plain])
def test_the_keep_line_names_the_commit_and_both_ways_on(
    repo: Path, reused: tuple[Path, str, str], route: Callable[[Path, Path], str]
) -> None:
    tree, _judged, later = reused

    said = route(repo, tree)

    assert tree.is_dir()
    assert later in said
    assert "tag --no-sign" in said
    assert _WHOLE in said
    assert "14 days" in said


def test_the_worktree_remove_event_logs_the_same_ways_on(
    repo: Path, reused: tuple[Path, str, str], caplog: pytest.LogCaptureFixture
) -> None:
    tree, _judged, later = reused

    with caplog.at_level("WARNING"):
        WorktreeRemoveHandler().handle({"cwd": str(repo), "worktree_path": str(tree)})

    assert tree.is_dir()
    assert later in caplog.text
    assert _WHOLE in caplog.text


def test_a_detached_worktree_kept_for_its_reflog_names_the_whole_reap(tmp_path: Path) -> None:
    state = _state(tmp_path / _NAME, branch=None, reflog="1" * 40)

    (problem,) = reap_problems(state)

    assert "git branch <name>" in problem.text
    assert _WHOLE in problem.text


def test_a_reason_that_names_no_commit_gets_no_way_out(tmp_path: Path) -> None:
    assert own_record_way_out(tmp_path / _NAME, "its git directory could not be read") == ""


def test_the_way_out_says_the_whole_reap_pins_only_what_the_reflog_names(
    repo: Path, reused: tuple[Path, str, str]
) -> None:
    said = _reap(repo, reused[0])

    assert "a per-worktree ref" in said
