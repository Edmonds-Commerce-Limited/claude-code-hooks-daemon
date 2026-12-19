"""`delete_remote_branches`: the leased agent route for a remote branch the proof accepts.

It is built on `prove_remote_merged` (so the surviving-content tier applies) and
`push_leased_deletes` (so the delete holds a lease on the proven tip). A branch the proof
does not accept is refused and nothing is pushed.
"""

import subprocess
from collections.abc import Collection
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_cleanup
from claude_code_hooks_daemon.core.branch_cleanup import delete_remote_branches
from claude_code_hooks_daemon.core.remote_branch_proof import RemoteProof
from tests.support.git_fixtures import git_setup_timeout, run_git


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    """`dup` and `novel` are unmerged (main holds dup's file in another commit); `done` is merged."""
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
    run_git(work, "remote", "set-head", "origin", "main")
    for name in ("dup", "novel"):
        run_git(work, "checkout", "-q", "-b", name, "main")
        (work / f"{name}.txt").write_text(f"{name}\n", encoding="utf-8")
        run_git(work, "add", f"{name}.txt")
        run_git(work, "commit", "-m", name)
        run_git(work, "push", "-u", "origin", name)
        run_git(work, "checkout", "-q", "main")
    (work / "dup.txt").write_text("dup\n", encoding="utf-8")
    run_git(work, "add", "dup.txt")
    run_git(work, "commit", "-m", "same file, independent commit")
    run_git(work, "checkout", "-q", "-b", "done", "main")
    (work / "done.txt").write_text("done\n", encoding="utf-8")
    run_git(work, "add", "done.txt")
    run_git(work, "commit", "-m", "done")
    run_git(work, "push", "-u", "origin", "done")
    run_git(work, "checkout", "-q", "main")
    run_git(work, "merge", "--no-ff", "-m", "Merge done", "done")
    run_git(work, "push", "origin", "main")
    run_git(work, "fetch", "origin")
    return work


def _out(work: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(work), *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=git_setup_timeout(),
    ).stdout


def _remote_heads(work: Path) -> str:
    return _out(work, "ls-remote", "--heads", "origin")


def test_a_merged_branch_is_deleted_and_its_report_names_the_holder(clone: Path) -> None:
    tip = _out(clone, "rev-parse", "origin/done").strip()
    report = delete_remote_branches(clone, BranchesConfig(), "main", ["done"])
    assert report.deleted_remote == ("origin/done",)
    assert report.commands == (f"origin/done at {tip[:12]}, held by origin/main",)
    assert "refs/heads/done" not in _remote_heads(clone)


def test_a_same_content_branch_is_superseded_by_the_live_default(clone: Path) -> None:
    """Main (live, fresh) holds dup's patch byte-exactly in another commit (#628 item 5)."""
    report = delete_remote_branches(clone, BranchesConfig(), "main", ["dup"])
    assert report.deleted_remote == ("origin/dup",)
    assert "refs/heads/dup" not in _remote_heads(clone)


def test_a_branch_with_one_unpicked_commit_is_not_superseded(clone: Path) -> None:
    """The twin of the above: main holds only the first of two commits, so it is refused."""
    run_git(clone, "checkout", "-q", "-b", "half", "main~1")
    for name in ("half-a", "half-b"):
        (clone / f"{name}.txt").write_text(f"{name}\n", encoding="utf-8")
        run_git(clone, "add", f"{name}.txt")
        run_git(clone, "commit", "-m", name)
    run_git(clone, "push", "-u", "origin", "half")
    run_git(clone, "checkout", "-q", "main")
    (clone / "half-a.txt").write_text("half-a\n", encoding="utf-8")
    run_git(clone, "add", "half-a.txt")
    run_git(clone, "commit", "-m", "half-a, independent commit")
    run_git(clone, "push", "origin", "main")
    run_git(clone, "fetch", "origin")
    report = delete_remote_branches(clone, BranchesConfig(), "main", ["half"])
    assert report.deleted_remote == ()
    assert "refs/heads/half" in _remote_heads(clone)


def test_a_branch_the_proof_refuses_is_not_deleted(clone: Path) -> None:
    report = delete_remote_branches(clone, BranchesConfig(), "main", ["novel"])
    assert report.deleted_remote == ()
    assert report.commands == ()
    assert any("novel" in line and "neither merged" in line for line in report.skipped)
    assert "refs/heads/novel" in _remote_heads(clone)


def test_one_refused_name_does_not_stop_a_proven_one(clone: Path) -> None:
    report = delete_remote_branches(clone, BranchesConfig(), "main", ["novel", "done"])
    assert report.deleted_remote == ("origin/done",)
    heads = _remote_heads(clone)
    assert "refs/heads/novel" in heads
    assert "refs/heads/done" not in heads


def test_the_default_branch_is_refused_before_any_git_runs(clone: Path) -> None:
    report = delete_remote_branches(clone, BranchesConfig(), "main", ["main"])
    assert report.deleted_remote == ()
    assert any("default branch" in line for line in report.skipped)
    assert "refs/heads/main" in _remote_heads(clone)


def test_a_moved_remote_tip_is_refused_by_the_lease(
    clone: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A commit pushed to the branch between the proof and the push is never lost."""
    real = branch_cleanup.prove_remote_merged

    def prove_then_move(
        directory: Path,
        remote: str,
        names: list[str],
        default: str,
        branches: BranchesConfig,
        also_deleting: Collection[str] = (),
    ) -> RemoteProof:
        proof = real(directory, remote, names, default, branches, also_deleting)
        run_git(clone, "checkout", "-q", "done")
        (clone / "late.txt").write_text("late\n", encoding="utf-8")
        run_git(clone, "add", "late.txt")
        run_git(clone, "commit", "-m", "late")
        run_git(clone, "push", "origin", "done")
        run_git(clone, "checkout", "-q", "main")
        return proof

    monkeypatch.setattr(branch_cleanup, "prove_remote_merged", prove_then_move)
    report = delete_remote_branches(clone, BranchesConfig(), "main", ["done"])
    assert report.deleted_remote == ()
    assert report.skipped
    assert "refs/heads/done" in _remote_heads(clone)
