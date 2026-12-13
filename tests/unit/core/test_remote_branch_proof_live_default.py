"""A remote delete resolves the remote's default branch live, never from a cached origin/HEAD.

The clone's ``refs/remotes/origin/HEAD`` is a record made at clone time. When the
remote's HEAD moves to another branch, that record names the OLD default; a branch
merged only into the old one must not read as merged.
"""

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.remote_branch_proof import prove_remote_merged
from tests.support.git_fixtures import git_setup_timeout, run_git


def _commit_file(work: Path, name: str) -> None:
    (work / f"{name}.txt").write_text(f"{name}\n", encoding="utf-8")
    run_git(work, "add", f"{name}.txt")
    run_git(work, "commit", "-m", name)


@pytest.fixture
def moved_default(tmp_path: Path) -> Path:
    """Remote default moved ``main`` -> ``trunk``; the clone still caches ``main``.

    ``old-only`` is merged into ``main`` only; ``new-only`` into ``trunk`` only.
    """
    origin = tmp_path / "origin.git"
    work = tmp_path / "work"
    run_git(tmp_path, "init", "--bare", "--initial-branch=main", str(origin))
    run_git(tmp_path, "init", "--initial-branch=main", str(work))
    run_git(work, "config", "user.email", "t@example.invalid")
    run_git(work, "config", "user.name", "Tester")
    run_git(work, "config", "commit.gpgsign", "false")
    run_git(work, "remote", "add", "origin", str(origin))
    run_git(work, "commit", "--allow-empty", "-m", "base")
    run_git(work, "push", "-u", "origin", "main")
    run_git(work, "checkout", "-q", "-b", "trunk", "main")
    run_git(work, "push", "-u", "origin", "trunk")
    for name, into in (("old-only", "main"), ("new-only", "trunk")):
        run_git(work, "checkout", "-q", "-b", name, into)
        _commit_file(work, name)
        run_git(work, "push", "-u", "origin", name)
        run_git(work, "checkout", "-q", into)
        run_git(work, "merge", "--ff-only", name)
        run_git(work, "push", "origin", into)
    run_git(work, "remote", "set-head", "origin", "main")
    run_git(origin, "symbolic-ref", "HEAD", "refs/heads/trunk")
    run_git(work, "fetch", "origin")
    return work


def test_the_cached_head_still_names_the_old_default(moved_default: Path) -> None:
    cached = subprocess.run(
        ["git", "-C", str(moved_default), "symbolic-ref", "refs/remotes/origin/HEAD"],
        check=True,
        capture_output=True,
        text=True,
        timeout=git_setup_timeout(),
    ).stdout.strip()
    assert cached == "refs/remotes/origin/main"


def test_a_branch_merged_only_into_the_old_default_is_refused(moved_default: Path) -> None:
    proof = prove_remote_merged(moved_default, "origin", ["old-only"], "main", BranchesConfig())
    assert proof.tips == {}
    assert "trunk" in proof.problems["old-only"]


def test_a_branch_merged_into_the_live_default_is_allowed(moved_default: Path) -> None:
    proof = prove_remote_merged(moved_default, "origin", ["new-only"], "trunk", BranchesConfig())
    assert set(proof.tips) == {"new-only"}
    assert proof.problems == {}


def test_an_unreachable_remote_is_refused(moved_default: Path, tmp_path: Path) -> None:
    run_git(moved_default, "remote", "set-url", "origin", str(tmp_path / "gone.git"))
    proof = prove_remote_merged(moved_default, "origin", ["new-only"], "trunk", BranchesConfig())
    assert proof.tips == {}
    assert "new-only" in proof.problems
