"""A ref the command itself deletes does not hold a removed worktree's commit (GitHub #1121).

The command is judged before any of it runs, so a tag it deletes is still there when git is
asked. Counting that tag as a holder let one command delete both the tag and the worktree,
and with them the only names of a commit.
"""

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_destructive_git_reflog_only_commit import (
    _allowed,
    _git,
    _reason_denied,
    _reflog_only_commit,
    handler,
    repo,
    wt,
)

from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler

__all__ = ["handler", "repo", "wt"]

_DROPS = [
    "git tag -d t",
    "git tag --delete t",
    "git update-ref -d refs/tags/t",
    "git tag -f t main",
    'git tag -d "$T"',
    "git tag -l | xargs git tag -d",
]
_REMOVALS = ["git worktree remove {wt}", "rm -rf {wt}"]


def _detached_with_tag(wt: Path, tag: str = "t") -> str:
    """The worktree sits on a detached commit that only ``tag`` holds."""
    _git(wt, "checkout", "-q", "--detach")
    (wt / "own.txt").write_text("own")
    _git(wt, "add", "own.txt")
    _git(wt, "commit", "-q", "-m", "own")
    _git(wt, "tag", "--no-sign", tag)
    return _git(wt, "rev-parse", "HEAD")


@pytest.mark.parametrize("removal", _REMOVALS)
@pytest.mark.parametrize("drop", _DROPS)
def test_the_head_held_only_by_a_dropped_tag_is_refused(
    handler: DestructiveGitHandler, repo: Path, wt: Path, drop: str, removal: str
) -> None:
    _detached_with_tag(wt)
    remove = removal.format(wt=wt)
    assert _allowed(handler, remove, repo)
    assert "wt" in _reason_denied(handler, f"{drop} && {remove}", repo)


@pytest.mark.parametrize("removal", _REMOVALS)
def test_the_order_does_not_matter(
    handler: DestructiveGitHandler, repo: Path, wt: Path, removal: str
) -> None:
    _detached_with_tag(wt)
    _reason_denied(handler, f"{removal.format(wt=wt)} && git tag -d t", repo)


@pytest.mark.parametrize("removal", _REMOVALS)
def test_a_reflog_commit_held_only_by_a_dropped_tag_is_refused(
    handler: DestructiveGitHandler, repo: Path, wt: Path, removal: str
) -> None:
    sha = _reflog_only_commit(wt)
    _git(repo, "tag", "--no-sign", "t", sha)
    remove = removal.format(wt=wt)
    assert _allowed(handler, remove, repo)
    assert sha in _reason_denied(handler, f"git tag -d t && {remove}", repo)


@pytest.mark.parametrize("removal", _REMOVALS)
@pytest.mark.parametrize("drop", ["git tag -d u", "git tag -d t", "git update-ref -d refs/tags/u"])
def test_another_holder_still_counts(
    handler: DestructiveGitHandler, repo: Path, wt: Path, drop: str, removal: str
) -> None:
    """Two tags hold the commit and the command deletes one of them."""
    sha = _detached_with_tag(wt)
    _git(repo, "tag", "--no-sign", "u", sha)
    assert _allowed(handler, f"{drop} && {removal.format(wt=wt)}", repo)


def test_an_unrelated_tag_beside_a_branch_worktree_passes(
    handler: DestructiveGitHandler, repo: Path, wt: Path
) -> None:
    _git(repo, "tag", "--no-sign", "old")
    assert _allowed(handler, f"git tag -d old && git worktree remove {wt}", repo)
