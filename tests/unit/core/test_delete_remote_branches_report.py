"""What a remote delete reports: a merged one names the ref that proved it, any other keeps its restore line."""

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_cleanup import delete_remote_branches
from tests.support.git_fixtures import git_setup_timeout, run_git

_CONFIG = BranchesConfig(default="main", integration_lines=["release/*"])


def _rev(work: Path, ref: str) -> str:
    return subprocess.run(
        ["git", "-C", str(work), "rev-parse", ref],
        check=True,
        capture_output=True,
        text=True,
        timeout=git_setup_timeout(),
    ).stdout.strip()


def _branch(work: Path, name: str, start: str) -> None:
    run_git(work, "checkout", "-q", "-b", name, start)
    (work / f"{name.replace('/', '_')}.txt").write_text(f"{name}\n", encoding="utf-8")
    run_git(work, "add", "-A")
    run_git(work, "commit", "-m", name)
    run_git(work, "push", "-u", "origin", name)


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    """``done`` is merged into main; ``on-line`` only into ``release/1``."""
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
    run_git(work, "checkout", "-q", "-b", "release/1", "main")
    run_git(work, "push", "-u", "origin", "release/1")
    _branch(work, "done", "main")
    run_git(work, "checkout", "-q", "main")
    run_git(work, "merge", "--ff-only", "done")
    run_git(work, "push", "origin", "main")
    _branch(work, "on-line", "release/1")
    run_git(work, "checkout", "-q", "release/1")
    run_git(work, "merge", "--ff-only", "on-line")
    run_git(work, "push", "origin", "release/1")
    run_git(work, "checkout", "-q", "main")
    run_git(work, "fetch", "origin")
    return work


def test_a_merged_remote_delete_names_the_default_that_holds_it(clone: Path) -> None:
    tip = _rev(clone, "origin/done")
    report = delete_remote_branches(clone, _CONFIG, "main", ["done"])
    assert report.deleted_remote == ("origin/done",), report.skipped
    assert report.commands == (f"origin/done at {tip[:12]}, held by origin/main",)
    assert not any("git push" in line for line in report.commands)


def test_a_branch_merged_into_an_integration_line_names_that_line(clone: Path) -> None:
    tip = _rev(clone, "origin/on-line")
    report = delete_remote_branches(clone, _CONFIG, "main", ["on-line"])
    assert report.deleted_remote == ("origin/on-line",), report.skipped
    assert report.commands == (f"origin/on-line at {tip[:12]}, held by origin/release/1",)
