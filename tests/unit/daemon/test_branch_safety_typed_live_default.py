"""A typed ``delete-branch`` proves against the LIVE default, never a stale tracking ref.

Real git with a bare origin. The tracking ref of the default is as last fetched, so a
remote that moved on without a fetch must not let a stale proof delete a branch. A
checked-out branch is refused whatever proves it; the detach-then-delete route belongs
to ``release_kept_branch`` (tests/unit/core/test_release_kept_branch.py).
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.daemon.branch_safety import (
    REFUSAL_WORKTREE,
    TIER_REMOTE_HELD,
    classify_branch,
    delete_branches,
)
from claude_code_hooks_daemon.utils.remote_refs import LazyRemoteRefs


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _commit(repo: Path, filename: str) -> None:
    (repo / filename).write_text(f"{filename}\n", encoding="utf-8")
    _git(repo, "add", filename)
    _git(repo, "commit", "-q", "-m", filename)


@pytest.fixture
def origin(tmp_path: Path) -> Path:
    path = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(path))
    return path


@pytest.fixture
def repo(tmp_path: Path, origin: Path) -> Path:
    """`feat` is one commit ahead of main; origin/main was fetched holding it."""
    root = tmp_path / "repo"
    _git(tmp_path, "clone", "-q", str(origin), str(root))
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _git(root, "config", "commit.gpgsign", "false")
    _git(root, "checkout", "-q", "-b", "main")
    _commit(root, "root.txt")
    _git(root, "push", "-q", "-u", "origin", "main")
    _git(root, "remote", "set-head", "origin", "main")
    _git(root, "checkout", "-q", "-b", "feat")
    _commit(root, "feat.txt")
    _git(root, "push", "-q", "origin", "feat:main")
    _git(root, "fetch", "-q", "origin")
    _git(root, "checkout", "-q", "main")
    return root


def _delete(repo: Path, name: str) -> tuple[bool, tuple[str, ...]]:
    report = delete_branches(
        repo,
        [name],
        protected_ref="main",
        content_tier=False,
        remote="origin",
        skip_refused=True,
    )
    return name in report.deleted, report.blockers


def test_a_branch_merged_into_the_live_default_is_deleted(repo: Path) -> None:
    deleted, _ = _delete(repo, "feat")
    assert deleted
    assert _git(repo, "branch", "--list", "feat") == ""


def test_a_stale_tracking_ref_does_not_prove_when_the_live_default_moved_back(
    repo: Path, origin: Path
) -> None:
    root_sha = _git(repo, "rev-parse", "main")
    assert _git(repo, "merge-base", "--is-ancestor", "feat", "origin/main") == ""
    # The remote default moves without a fetch: the tracking ref still holds feat.
    _git(origin, "update-ref", "refs/heads/main", root_sha)
    assert _git(repo, "rev-parse", "origin/main") == _git(repo, "rev-parse", "feat")

    deleted, blockers = _delete(repo, "feat")

    assert not deleted
    assert blockers
    assert _git(repo, "branch", "--list", "feat") != ""


def test_a_stale_tracking_ref_does_not_classify_as_proven(repo: Path, origin: Path) -> None:
    _git(origin, "update-ref", "refs/heads/main", _git(repo, "rev-parse", "main"))
    verdict = classify_branch(
        repo,
        "feat",
        protected_ref="main",
        content_tier=False,
        remote_listing=LazyRemoteRefs(repo, "origin"),
    )
    assert verdict.is_safe is False


def test_a_checked_out_default_proven_branch_is_refused_not_detached(
    repo: Path, tmp_path: Path
) -> None:
    worktree = tmp_path / "wt"
    _git(repo, "worktree", "add", "-q", str(worktree), "feat")
    deleted, blockers = _delete(repo, "feat")
    assert not deleted
    assert blockers
    assert _git(repo, "branch", "--list", "feat") != ""
    # The typed route never moves a worktree's HEAD.
    assert _git(worktree, "symbolic-ref", "--short", "HEAD") == "feat"
    verdict = classify_branch(
        repo,
        "feat",
        protected_ref="main",
        content_tier=False,
        remote_listing=LazyRemoteRefs(repo, "origin"),
    )
    assert verdict.refusal == REFUSAL_WORKTREE


def test_a_checked_out_holder_proven_branch_is_refused(repo: Path, tmp_path: Path) -> None:
    # `held` is local-only; `holder` is built on it and pushed, so a live remote branch
    # (not the candidate's own ref) holds its tip.
    _git(repo, "checkout", "-q", "-b", "held", "feat")
    _commit(repo, "held.txt")
    _git(repo, "checkout", "-q", "-b", "holder")
    _commit(repo, "holder.txt")
    _git(repo, "push", "-q", "origin", "holder")
    _git(repo, "checkout", "-q", "main")
    # Holder-proven when idle ...
    idle = classify_branch(
        repo,
        "held",
        protected_ref="main",
        content_tier=False,
        remote_listing=LazyRemoteRefs(repo, "origin"),
    )
    assert idle.tier == TIER_REMOTE_HELD
    # ... and refused once a worktree has it checked out.
    _git(repo, "worktree", "add", "-q", str(tmp_path / "wt-held"), "held")
    deleted, blockers = _delete(repo, "held")
    assert not deleted
    assert blockers
    assert _git(repo, "branch", "--list", "held") != ""
