"""A remote delete resolves the remote's default branch live, never from a cached origin/HEAD.

The clone's ``refs/remotes/origin/HEAD`` is a record made at clone time. When the
remote's HEAD moves to another branch, that record names the OLD default; a branch
merged only into the old one must not read as merged.
"""

import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import remote_branch_proof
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


def test_an_exhausted_remote_budget_refuses_without_contacting_the_remote(
    moved_default: Path,
) -> None:
    proof = prove_remote_merged(
        moved_default, "origin", ["new-only"], "trunk", BranchesConfig(), remote_budget=0.0
    )
    assert proof.tips == {}
    assert "could not be confirmed" in proof.problems["new-only"]


def test_a_remote_budget_bounds_each_remote_call_of_the_proof(moved_default: Path) -> None:
    seen: list[float] = []
    real = remote_branch_proof.live_remote_listing

    def spy(*args: Any, **kwargs: Any) -> Any:
        seen.append(kwargs["timeout"])
        return real(*args, **kwargs)

    with patch.object(remote_branch_proof, "live_remote_listing", spy):
        prove_remote_merged(
            moved_default, "origin", ["new-only"], "trunk", BranchesConfig(), remote_budget=3.0
        )
    assert seen
    assert all(0 < value <= 3.0 for value in seen)


def test_a_named_default_the_remote_no_longer_has_is_refused(moved_default: Path) -> None:
    """``branches.default`` naming ``main`` does not skip the live read."""
    config = BranchesConfig(default="main")
    proof = prove_remote_merged(moved_default, "origin", ["old-only"], "main", config)
    assert proof.tips == {}
    assert "live default is `trunk`" in proof.problems["old-only"]


def test_a_named_default_the_remote_still_has_is_allowed(moved_default: Path) -> None:
    config = BranchesConfig(default="trunk")
    proof = prove_remote_merged(moved_default, "origin", ["new-only"], "trunk", config)
    assert set(proof.tips) == {"new-only"}


@pytest.fixture
def cached_head_matches(tmp_path: Path) -> Path:
    """The remote default and the cached ``origin/HEAD`` are both ``main``."""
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
    run_git(work, "checkout", "-q", "-b", "done", "main")
    _commit_file(work, "done")
    run_git(work, "push", "-u", "origin", "done")
    run_git(work, "checkout", "-q", "main")
    run_git(work, "merge", "--ff-only", "done")
    run_git(work, "push", "origin", "main")
    run_git(work, "remote", "set-head", "origin", "main")
    return work


@pytest.mark.parametrize("named", ["auto", "main"])
def test_the_merged_branch_is_proven_while_the_remote_answers(
    cached_head_matches: Path, named: str
) -> None:
    proof = prove_remote_merged(
        cached_head_matches, "origin", ["done"], "main", BranchesConfig(default=named)
    )
    assert set(proof.tips) == {"done"}, proof.problems


@pytest.mark.parametrize("named", ["auto", "main"])
def test_an_unreachable_remote_is_refused_with_the_live_read_reason(
    cached_head_matches: Path, tmp_path: Path, named: str
) -> None:
    run_git(cached_head_matches, "remote", "set-url", "origin", str(tmp_path / "gone.git"))
    proof = prove_remote_merged(
        cached_head_matches, "origin", ["done"], "main", BranchesConfig(default=named)
    )
    assert proof.tips == {}
    assert "could not be read live" in proof.problems["done"]
