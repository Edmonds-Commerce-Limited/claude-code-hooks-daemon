"""An unmerged agent branch with a remote copy is not deleted locally without the vote.

A pushed, unmerged agent branch whose local copy is deleted ends in no state: its creator
and touch records go with it and the remote copy is an unrecorded orphan (Plan 00665 A3).
Every local delete goes through ``delete_branches``, so the refusal lives there.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_delete_decision import Scope, decide_deletions
from claude_code_hooks_daemon.daemon.branch_safety import (
    TIER_UNPROVEN,
    delete_branches,
)
from claude_code_hooks_daemon.utils import git_repo
from claude_code_hooks_daemon.utils.git_repo import GitResult

_ENV = {
    "GIT_AUTHOR_NAME": "Test Author",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test Author",
    "GIT_COMMITTER_EMAIL": "test@example.com",
    "PATH": "/usr/bin:/bin",
}

AGENT = "agent-abc123-x1"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env={**_ENV, "HOME": str(repo)},
    ).stdout


def _commit(repo: Path, name: str) -> None:
    (repo / f"{name}.txt").write_text(f"{name}\n", encoding="utf-8")
    _git(repo, "add", f"{name}.txt")
    _git(repo, "commit", "-m", f"Add {name}")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    bare = tmp_path / "remote.git"
    _git(tmp_path, "init", "--quiet", "--bare", "-b", "main", str(bare))
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-b", "main")
    _commit(path, "base")
    _git(path, "remote", "add", "origin", str(bare))
    _git(path, "push", "--quiet", "origin", "main")
    return path


def _pushed_branch(repo: Path, name: str, *, merge: bool = False) -> None:
    _git(repo, "checkout", "-q", "-b", name)
    _commit(repo, name)
    _git(repo, "push", "--quiet", "origin", name)
    _git(repo, "checkout", "-q", "main")
    if merge:
        _git(repo, "merge", "-q", "--no-ff", "-m", f"merge {name}", name)


def _delete(repo: Path, name: str) -> tuple[bool, str]:
    report = delete_branches(repo, [name], protected_ref="main", remote="origin")
    return name in report.deleted, "\n".join(report.blockers)


def _exists(repo: Path, name: str) -> bool:
    return bool(_git(repo, "branch", "--list", name).strip())


def test_an_unmerged_pushed_agent_branch_is_refused_and_names_the_vote(repo: Path) -> None:
    _pushed_branch(repo, AGENT)
    report = delete_branches(repo, [AGENT], protected_ref="main", remote="origin")
    # Its own copy at the exact tip does not prove an agent branch (#817): a local-only
    # delete would orphan the remote copy, so the vote is the only route, from every route.
    assert report.classifications[0].tier == TIER_UNPROVEN
    assert AGENT not in report.deleted
    assert report.refused
    assert f"branch-reject request {AGENT}" in "\n".join(report.blockers)
    assert _exists(repo, AGENT)


def test_a_merged_agent_branch_with_a_remote_copy_is_deleted(repo: Path) -> None:
    _pushed_branch(repo, AGENT, merge=True)
    _git(repo, "push", "--quiet", "origin", "main")
    deleted, _ = _delete(repo, AGENT)
    assert deleted
    assert not _exists(repo, AGENT)


def _line_holding(repo: Path, line: str, name: str) -> None:
    """A branch ``line`` on the remote into which the pushed branch ``name`` is merged."""
    _git(repo, "checkout", "-q", "-b", line, "main")
    _git(repo, "merge", "-q", "--no-ff", "-m", f"merge {name}", name)
    _git(repo, "push", "--quiet", "origin", line)
    _git(repo, "checkout", "-q", "main")


def _delete_with_lines(repo: Path, name: str) -> tuple[bool, str]:
    report = delete_branches(
        repo, [name], protected_ref="main", remote="origin", line_names=["line/*"]
    )
    return name in report.deleted, "\n".join(report.blockers)


@pytest.mark.parametrize("other", [None, "a-branch-on-top"])
def test_an_agent_branch_merged_into_a_declared_line_is_deleted(
    repo: Path, other: str | None
) -> None:
    """The line keeps the work, so there is nothing to vote on (GitHub #1200)."""
    _pushed_branch(repo, AGENT)
    _line_holding(repo, "line/one", AGENT)
    if other is not None:
        _git(repo, "push", "--quiet", "origin", f"line/one:refs/heads/{other}")
        _git(repo, "fetch", "--quiet", "origin")
    deleted, blockers = _delete_with_lines(repo, AGENT)
    assert blockers == ""
    assert deleted
    assert not _exists(repo, AGENT)
    # The remote copy stays removable on the same proof, so nothing is left behind.
    config = BranchesConfig(integration_lines=["line/*"])
    remote = decide_deletions(repo, config, "main", [AGENT], scope=Scope.REMOTE, refusals=())[AGENT]
    assert remote.allowed


def _move_the_copy(repo: Path, base: str) -> str:
    """Put one more commit on ``base`` on the remote as the copy of AGENT; its id."""
    _git(repo, "checkout", "-q", "--detach", base)
    _commit(repo, "elsewhere")
    copy = _git(repo, "rev-parse", "HEAD").strip()
    _git(repo, "push", "--quiet", "origin", f"+{copy}:refs/heads/{AGENT}")
    _git(repo, "checkout", "-q", "main")
    return copy


@pytest.mark.parametrize("base", [AGENT, "main~0"])
@pytest.mark.parametrize("into", ["line/one", "main"])
def test_a_copy_that_holds_other_work_keeps_the_merged_local_branch(
    repo: Path, into: str, base: str
) -> None:
    """The local branch carries the record of who made the work on the remote."""
    _pushed_branch(repo, AGENT)
    if into == "main":
        _git(repo, "merge", "-q", "--no-ff", "-m", "merge", AGENT)
        _git(repo, "push", "--quiet", "origin", "main")
    else:
        _line_holding(repo, into, AGENT)
    copy = _move_the_copy(repo, base)
    deleted, blockers = _delete_with_lines(repo, AGENT)
    assert not deleted
    assert _exists(repo, AGENT)
    assert copy[:12] in blockers


@pytest.mark.parametrize("into", ["line/one", "main"])
def test_a_copy_behind_the_merged_local_branch_does_not_keep_it(repo: Path, into: str) -> None:
    _pushed_branch(repo, AGENT)
    _git(repo, "checkout", "-q", AGENT)
    _commit(repo, "later")
    _git(repo, "checkout", "-q", "main")
    if into == "main":
        _git(repo, "merge", "-q", "--no-ff", "-m", "merge", AGENT)
        _git(repo, "push", "--quiet", "origin", "main")
    else:
        _line_holding(repo, into, AGENT)
    deleted, blockers = _delete_with_lines(repo, AGENT)
    assert blockers == ""
    assert deleted


def test_a_moved_copy_that_is_merged_too_does_not_keep_the_branch(repo: Path) -> None:
    _pushed_branch(repo, AGENT)
    _line_holding(repo, "line/one", AGENT)
    copy = _move_the_copy(repo, AGENT)
    _line_holding(repo, "line/two", copy)
    deleted, blockers = _delete_with_lines(repo, AGENT)
    assert blockers == ""
    assert deleted


def test_an_agent_branch_merged_into_an_ordinary_branch_still_needs_the_vote(repo: Path) -> None:
    _pushed_branch(repo, AGENT)
    _line_holding(repo, "feature-y", AGENT)
    deleted, blockers = _delete_with_lines(repo, AGENT)
    assert not deleted
    assert f"branch-reject request {AGENT}" in blockers


def test_a_line_that_moved_on_the_remote_since_the_last_fetch_proves_nothing(repo: Path) -> None:
    _pushed_branch(repo, AGENT)
    _line_holding(repo, "line/one", AGENT)
    bare = repo.parent / "remote.git"
    _git(bare, "update-ref", "refs/heads/line/one", "refs/heads/main")
    deleted, blockers = _delete_with_lines(repo, AGENT)
    assert not deleted
    assert f"branch-reject request {AGENT}" in blockers


def test_a_non_agent_branch_at_its_own_copys_exact_tip_is_deleted_without_a_vote(
    repo: Path,
) -> None:
    """Its own live remote copy at the exact tip proves it (#817); no agent vote applies."""
    _pushed_branch(repo, "feature-x")
    deleted, blockers = _delete(repo, "feature-x")
    assert deleted
    assert "branch-reject request" not in blockers
    assert not _exists(repo, "feature-x")


def test_a_non_agent_branch_ahead_of_its_own_copy_is_still_refused(repo: Path) -> None:
    _pushed_branch(repo, "feature-x")
    _git(repo, "checkout", "-q", "feature-x")
    _commit(repo, "unpushed")
    _git(repo, "checkout", "-q", "main")
    deleted, blockers = _delete(repo, "feature-x")
    assert not deleted
    assert "branch-reject request" not in blockers
    assert _exists(repo, "feature-x")


def test_a_creator_record_makes_any_name_an_agent_branch(repo: Path) -> None:
    _pushed_branch(repo, "feature-x")
    _git(repo, "config", "branch.feature-x.hooksDaemonCreator", "sess:agent1")
    deleted, blockers = _delete(repo, "feature-x")
    assert not deleted
    assert "branch-reject request feature-x" in blockers


def test_an_agent_branch_no_remote_holds_is_not_refused_by_this_rule(repo: Path) -> None:
    _git(repo, "checkout", "-q", "-b", AGENT)
    _commit(repo, "local-only")
    _git(repo, "checkout", "-q", "main")
    _, blockers = _delete(repo, AGENT)
    assert "has a remote copy" not in blockers


def test_an_unreadable_remote_listing_refuses(repo: Path) -> None:
    _pushed_branch(repo, AGENT)
    real = git_repo.run_git

    def failing(repository: Path, *args: str, timeout: float = 5.0) -> GitResult:
        if args and args[0] == "for-each-ref" and "refs/remotes/" in args:
            return subprocess.CompletedProcess(args, 128, "", "boom")
        return real(repository, *args, timeout=timeout)

    with patch("claude_code_hooks_daemon.core.branch_records.run_git", failing):
        deleted, blockers = _delete(repo, AGENT)
    assert not deleted
    assert f"branch-reject request {AGENT}" in blockers
