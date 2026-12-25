"""An amended commit is judged on everything it introduces (GitHub #1089).

``git commit --amend`` replaces HEAD by a commit on HEAD's parent. A line HEAD already holds
is therefore introduced again, though the staged diff against HEAD does not show it.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_sensitive_content_renames import (
    _HIT,
    _commit,
    _git,
    _reset_state,
    handler,
    repo,
)

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.sensitive_content import (
    SensitiveContentHandler,
)

__all__ = ["_reset_state", "handler", "repo"]


def _term_in_head(repo: Path) -> None:
    (repo / "note.txt").write_text(_HIT)
    _git(repo, "add", "note.txt")
    _git(repo, "commit", "-q", "-m", "holds the term")
    (repo / "other.txt").write_text("harmless\n")
    _git(repo, "add", "other.txt")


def _decide(gate: SensitiveContentHandler, repo: Path, command: str) -> Decision:
    hook_input = _commit(repo, command)
    return gate.handle(hook_input).decision if gate.matches(hook_input) else Decision.ALLOW


@pytest.mark.parametrize(
    "command",
    [
        "git commit --amend --no-edit",
        "git commit --am --no-edit",
        "git commit -a --amend --no-edit",
        "git commit --amend --no-edit -- other.txt",
        "git commit --amend --no-edit --include other.txt",
        "git add other.txt && git commit --amend --no-edit",
    ],
)
def test_a_term_the_replaced_commit_added_is_denied(
    handler: SensitiveContentHandler, repo: Path, command: str
) -> None:
    _term_in_head(repo)
    assert _decide(handler, repo, command) == Decision.DENY


def test_an_ordinary_commit_on_top_is_not_blamed_for_it(
    handler: SensitiveContentHandler, repo: Path
) -> None:
    _term_in_head(repo)
    assert _decide(handler, repo, "git commit -m more") == Decision.ALLOW


def test_a_term_only_older_commits_hold_is_not_blamed_on_the_amended_one(
    handler: SensitiveContentHandler, repo: Path
) -> None:
    _term_in_head(repo)
    _git(repo, "commit", "-q", "-m", "one more")
    (repo / "third.txt").write_text("harmless\n")
    _git(repo, "add", "third.txt")
    assert _decide(handler, repo, "git commit --amend --no-edit") == Decision.ALLOW


@pytest.mark.parametrize(
    ("staged", "command"),
    [
        (True, "git commit --amend --no-edit"),
        (False, "git commit -a --amend --no-edit"),
        (False, "git commit --amend --no-edit note.txt"),
    ],
)
def test_an_amend_that_takes_the_term_out_is_allowed(
    handler: SensitiveContentHandler, repo: Path, staged: bool, command: str
) -> None:
    _term_in_head(repo)
    (repo / "note.txt").write_text("harmless\n")
    if staged:
        _git(repo, "add", "note.txt")
    assert _decide(handler, repo, command) == Decision.ALLOW


def test_the_first_commit_of_a_repository_is_judged_whole(
    handler: SensitiveContentHandler, tmp_path: Path
) -> None:
    root = tmp_path / "fresh"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "probe@example.invalid")
    _git(root, "config", "user.name", "T")
    _git(root, "config", "commit.gpgsign", "false")
    (root / "note.txt").write_text(_HIT)
    _git(root, "add", "note.txt")
    _git(root, "commit", "-q", "-m", "first")
    assert _decide(handler, root, "git commit --amend --no-edit") == Decision.DENY


def test_an_amended_merge_is_not_blamed_for_the_branch_it_merged(
    handler: SensitiveContentHandler, repo: Path
) -> None:
    _git(repo, "switch", "-q", "-c", "side")
    _term_in_head(repo)
    _git(repo, "commit", "-q", "-m", "side work")
    _git(repo, "switch", "-q", "-")
    _git(repo, "merge", "-q", "--no-ff", "-m", "merge", "side")
    assert _decide(handler, repo, "git commit --amend --no-edit") == Decision.ALLOW


def _shallow_clone(repo: Path, target: Path) -> Path:
    _git(repo.parent, "clone", "-q", "--depth", "1", repo.as_uri(), str(target))
    _git(target, "config", "user.email", "probe@example.invalid")
    _git(target, "config", "user.name", "T")
    _git(target, "config", "commit.gpgsign", "false")
    return target


def test_a_shallow_clone_is_not_blamed_for_the_whole_project(
    handler: SensitiveContentHandler, repo: Path, tmp_path: Path
) -> None:
    """HEAD names a parent the clone does not hold: it is no first commit."""
    _term_in_head(repo)
    _git(repo, "commit", "-q", "-m", "one more")
    clone = _shallow_clone(repo, tmp_path / "shallow")
    (clone / "third.txt").write_text("harmless\n")
    _git(clone, "add", "third.txt")
    assert _decide(handler, clone, "git commit --amend --no-edit") == Decision.ALLOW


def test_what_is_staged_in_a_shallow_clone_is_judged(
    handler: SensitiveContentHandler, repo: Path, tmp_path: Path
) -> None:
    clone = _shallow_clone(repo, tmp_path / "shallow")
    (clone / "third.txt").write_text(_HIT)
    _git(clone, "add", "third.txt")
    assert _decide(handler, clone, "git commit --amend --no-edit") == Decision.DENY
