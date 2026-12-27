"""The ``remote-held`` tier for a typed local delete: who may vouch.

A remote ref that is itself another candidate of the same run never vouches, so two
branches holding each other prove neither; and a branch checked out in a worktree is
never taken by the holder path.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_delete_decision import Scope, decide_deletions
from claude_code_hooks_daemon.daemon.branch_safety import (
    TIER_REMOTE_HELD,
    TIER_UNPROVEN,
    classify_branch,
    delete_branches,
)
from claude_code_hooks_daemon.utils.remote_refs import LazyRemoteRefs


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """`low` is local-only; `high` is built on it and pushed; main is checked out."""
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    root = tmp_path / "repo"
    _git(tmp_path, "clone", "-q", str(origin), str(root))
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _git(root, "config", "commit.gpgsign", "false")
    _git(root, "checkout", "-q", "-b", "main")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    _git(root, "push", "-q", "-u", "origin", "main")
    _git(root, "remote", "set-head", "origin", "main")
    _git(root, "checkout", "-q", "-b", "low")
    (root / "low.txt").write_text("low\n", encoding="utf-8")
    _git(root, "add", "low.txt")
    _git(root, "commit", "-q", "-m", "low work")
    _git(root, "checkout", "-q", "-b", "high")
    (root / "high.txt").write_text("high\n", encoding="utf-8")
    _git(root, "add", "high.txt")
    _git(root, "commit", "-q", "-m", "high work")
    _git(root, "push", "-q", "origin", "high")
    _git(root, "checkout", "-q", "main")
    return root


def _classify(
    repo: Path, name: str, others: tuple[str, ...] = (), ignore_worktree: bool = False
) -> str | None:
    verdict = classify_branch(
        repo,
        name,
        protected_ref="main",
        content_tier=False,
        remote_listing=LazyRemoteRefs(repo, "origin"),
        other_candidates=others,
        ignore_worktree=ignore_worktree,
    )
    return verdict.tier


def test_a_holder_that_is_not_a_candidate_vouches(repo: Path) -> None:
    assert _classify(repo, "low") == TIER_REMOTE_HELD


def test_a_holder_that_is_itself_a_candidate_never_vouches(repo: Path) -> None:
    assert _classify(repo, "low", ("low", "high")) == TIER_UNPROVEN


def test_mutual_holders_prove_neither_when_the_other_is_a_candidate(repo: Path) -> None:
    report = delete_branches(
        repo,
        ["low", "high"],
        protected_ref="main",
        content_tier=False,
        remote="origin",
        skip_refused=True,
    )
    assert "low" not in report.deleted
    assert _git(repo, "branch", "--list", "low") != ""


def test_a_branch_checked_out_in_a_worktree_is_never_taken_by_the_holder_path(
    repo: Path, tmp_path: Path
) -> None:
    _git(repo, "worktree", "add", "-q", str(tmp_path / "wt"), "low")
    assert _classify(repo, "low", ignore_worktree=True) == TIER_UNPROVEN


def test_the_holder_counts_for_a_branch_whose_worktree_is_taken_as_gone(
    repo: Path, tmp_path: Path
) -> None:
    """What ``delete-branch`` says once the worktree is removed; still no delete by itself."""
    _git(repo, "worktree", "add", "-q", str(tmp_path / "wt"), "low")
    verdict = classify_branch(
        repo,
        "low",
        protected_ref="main",
        content_tier=False,
        remote_listing=LazyRemoteRefs(repo, "origin"),
        worktree_gone=True,
    )
    assert verdict.tier == TIER_REMOTE_HELD
    with pytest.raises(ValueError, match="dry run only"):
        delete_branches(repo, ["low"], worktree_gone=True)
    assert _git(repo, "rev-parse", "low")


@pytest.mark.parametrize("ignore_checkouts", [False, True])
def test_the_decision_never_holder_proves_a_checked_out_branch(
    repo: Path, tmp_path: Path, ignore_checkouts: bool
) -> None:
    _git(repo, "worktree", "add", "-q", str(tmp_path / "wt"), "low")
    live = {"high": _git(repo, "rev-parse", "high")}
    decision = decide_deletions(
        repo,
        BranchesConfig(default="main", remote="origin"),
        "main",
        ["low"],
        scope=Scope.LOCAL,
        live_tips=live,
        refusals=(),
        ignore_checkouts=ignore_checkouts,
    )["low"]
    assert not decision.allowed
    assert decision.proof is None
