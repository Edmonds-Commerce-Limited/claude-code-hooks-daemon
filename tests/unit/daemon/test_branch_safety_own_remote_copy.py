"""A branch's own live remote copy at EXACTLY its tip proves a local delete (GitHub #817).

The proof is read from the live ``ls-remote`` listing, never from a remote-tracking ref.
A copy that is merely ahead, diverged, deleted, unknown locally or unreadable proves
nothing, and the refusal then says why. The copy is named as ``own remote copy``.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.daemon.branch_safety import (
    TIER_REMOTE_HELD,
    TIER_UNPROVEN,
    BranchClassification,
    classify_branch,
)
from claude_code_hooks_daemon.daemon.cli import _unproven_content_lines
from claude_code_hooks_daemon.utils.remote_refs import RemoteRefs, list_remote_refs

_ENV = {
    "GIT_AUTHOR_NAME": "Test Author",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test Author",
    "GIT_COMMITTER_EMAIL": "test@example.com",
    "PATH": "/usr/bin:/bin",
}


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env={**_ENV, "HOME": str(repo)},
    ).stdout.strip()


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
    _git(path, "remote", "set-head", "origin", "main")
    return path


def _classify(repo: Path, name: str) -> BranchClassification:
    return classify_branch(
        repo,
        name,
        protected_ref="origin/main",
        remote_listing=list_remote_refs(repo, "origin"),
    )


def _pushed(repo: Path, name: str, *, upstream: bool) -> None:
    _git(repo, "checkout", "-q", "-b", name)
    _commit(repo, name)
    _git(repo, "push", "--quiet", *(["-u"] if upstream else []), "origin", name)
    _git(repo, "checkout", "-q", "main")


def _remote_ahead(repo: Path, name: str) -> None:
    """Push one more commit to the remote copy of ``name`` and fetch it; local stays behind."""
    _git(repo, "checkout", "-q", "-b", "side", name)
    _commit(repo, "remote-only")
    _git(repo, "push", "--quiet", "origin", f"side:{name}")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "branch", "-q", "-D", "side")
    _git(repo, "fetch", "--quiet", "origin")


@pytest.mark.parametrize("upstream", [True, False])
def test_an_own_copy_at_the_exact_tip_proves_the_local_delete(repo: Path, upstream: bool) -> None:
    _pushed(repo, "feature-x", upstream=upstream)
    verdict = _classify(repo, "feature-x")
    assert verdict.tier == TIER_REMOTE_HELD
    assert verdict.is_safe
    assert verdict.own_remote_copy == "origin/feature-x"
    assert "own remote copy origin/feature-x" in verdict.held_by
    assert "own remote copy origin/feature-x" in verdict.detail


def test_a_stale_tracking_ref_behind_the_live_sha_still_proves(repo: Path) -> None:
    _pushed(repo, "feature-x", upstream=True)
    _git(repo, "checkout", "-q", "feature-x")
    _commit(repo, "second")
    _git(repo, "push", "--quiet", "origin", "feature-x")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "update-ref", "refs/remotes/origin/feature-x", "feature-x~1")
    verdict = _classify(repo, "feature-x")
    assert verdict.tier == TIER_REMOTE_HELD
    assert verdict.own_remote_copy == "origin/feature-x"


def test_a_tracking_ref_at_the_tip_does_not_prove_when_the_live_copy_is_gone(repo: Path) -> None:
    _pushed(repo, "feature-x", upstream=True)
    _git(repo, "push", "--quiet", "origin", "--delete", "feature-x")
    _git(repo, "update-ref", "refs/remotes/origin/feature-x", "feature-x")
    verdict = _classify(repo, "feature-x")
    assert verdict.tier == TIER_UNPROVEN
    assert not verdict.is_safe


def test_an_own_copy_ahead_of_the_local_tip_is_named_and_does_not_prove(repo: Path) -> None:
    _pushed(repo, "feature-x", upstream=True)
    _remote_ahead(repo, "feature-x")
    verdict = _classify(repo, "feature-x")
    assert verdict.tier == TIER_UNPROVEN
    assert verdict.own_remote_copy == "origin/feature-x"
    assert "ahead of this tip" in verdict.detail
    assert "exactly" in verdict.detail


def test_a_local_branch_ahead_of_its_remote_copy_is_not_held(repo: Path) -> None:
    _pushed(repo, "feature-x", upstream=True)
    _git(repo, "checkout", "-q", "feature-x")
    _commit(repo, "unpushed")
    _git(repo, "checkout", "-q", "main")
    verdict = _classify(repo, "feature-x")
    assert verdict.tier == TIER_UNPROVEN
    assert verdict.own_remote_copy == ""
    lines = _unproven_content_lines(verdict)
    assert any("unpushed.txt" in line and "content found only here" in line for line in lines)


def test_a_deleted_remote_copy_is_not_held(repo: Path) -> None:
    _pushed(repo, "feature-x", upstream=True)
    _git(repo, "push", "--quiet", "origin", "--delete", "feature-x")
    verdict = _classify(repo, "feature-x")
    assert verdict.tier == TIER_UNPROVEN
    assert verdict.own_remote_copy == ""


def test_a_diverged_own_copy_is_not_named(repo: Path) -> None:
    _pushed(repo, "feature-x", upstream=True)
    _git(repo, "checkout", "-q", "-b", "side", "feature-x")
    _commit(repo, "remote-only")
    _git(repo, "push", "--quiet", "origin", "side:feature-x")
    _git(repo, "checkout", "-q", "feature-x")
    _commit(repo, "local-only")
    _git(repo, "checkout", "-q", "main")
    verdict = _classify(repo, "feature-x")
    assert verdict.tier == TIER_UNPROVEN
    assert verdict.own_remote_copy == ""


def test_a_live_sha_the_clone_does_not_have_is_not_named(repo: Path, tmp_path: Path) -> None:
    _pushed(repo, "feature-x", upstream=True)
    other = tmp_path / "other"
    _git(tmp_path, "clone", "--quiet", "-b", "feature-x", str(tmp_path / "remote.git"), str(other))
    _commit(other, "elsewhere")
    _git(other, "push", "--quiet", "origin", "feature-x")
    verdict = _classify(repo, "feature-x")
    assert verdict.tier == TIER_UNPROVEN
    assert verdict.own_remote_copy == ""


def test_a_failed_listing_names_no_own_copy(repo: Path) -> None:
    _pushed(repo, "feature-x", upstream=True)
    verdict = classify_branch(
        repo,
        "feature-x",
        protected_ref="origin/main",
        remote_listing=RemoteRefs("origin", failure="ls-remote timed out"),
    )
    assert verdict.own_remote_copy == ""


def test_the_listing_says_the_content_is_on_the_own_remote_copy(repo: Path) -> None:
    _pushed(repo, "feature-x", upstream=False)
    _remote_ahead(repo, "feature-x")
    verdict = _classify(repo, "feature-x")
    lines = _unproven_content_lines(verdict)
    assert lines, "the files absent from the default are still listed"
    assert not any("content found only here" in line for line in lines)
    assert any("feature-x.txt" in line and "origin/feature-x" in line for line in lines)


def test_a_branch_nothing_holds_keeps_the_only_here_listing(repo: Path) -> None:
    _git(repo, "checkout", "-q", "-b", "solo")
    _commit(repo, "solo")
    _git(repo, "checkout", "-q", "main")
    verdict = _classify(repo, "solo")
    assert verdict.own_remote_copy == ""
    assert _unproven_content_lines(verdict) == ["      content found only here: solo.txt"]
