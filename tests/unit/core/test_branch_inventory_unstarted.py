"""A branch created at the default tip and not yet worked on is open, not merged.

``git worktree add -b name path origin/main`` leaves the branch at the default
tip, which ancestry reads as merged: the sweep then deleted it (and its
worktree) before its first commit. Real repositories throughout: the subject is
git's own reflog.
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_cleanup import clean_sweep
from claude_code_hooks_daemon.core.branch_inventory import (
    BranchState,
    Pool,
    build_inventory,
    pool_of,
)

_CONFIG = BranchesConfig(default="main", unstarted_grace_hours=24)
_HOUR = 3600


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@example.com",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def _commit(repo: Path, name: str) -> None:
    (repo / name).write_text(f"{name}\n")
    _git(repo, "add", name)
    _git(repo, "commit", "-q", "-m", name)


def _branches(repo: Path) -> set[str]:
    out = _git(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads")
    return set(out.split())


def _reflog(repo: Path, name: str) -> Path:
    return repo / ".git" / "logs" / "refs" / "heads" / name


def _age_creation(repo: Path, name: str, hours: int) -> None:
    """Rewrite every timestamp of the branch's reflog to ``hours`` ago."""
    path = _reflog(repo, name)
    then = int(time.time()) - hours * _HOUR
    lines = []
    for line in path.read_text().splitlines():
        head, _, rest = line.partition("\t")
        fields = head.split(" ")
        fields[-2] = str(then)
        lines.append(f"{' '.join(fields)}\t{rest}")
    path.write_text("\n".join(lines) + "\n")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q", "-b", "main")
    _commit(tmp_path, "base")
    return tmp_path


class TestUnstartedBranch:
    def test_just_created_branch_is_open_not_merged(self, repo: Path) -> None:
        _git(repo, "branch", "fresh")
        record = build_inventory(repo, _CONFIG).records["fresh"]
        assert record.state != BranchState.MERGED_DEFAULT
        assert pool_of(record.state) == Pool.OPEN

    def test_just_created_branch_survives_the_clean_sweep(self, repo: Path) -> None:
        _git(repo, "branch", "fresh")
        report = clean_sweep(repo, _CONFIG, dry_run=False)
        assert report.deleted == ()
        assert "fresh" in _branches(repo)

    def test_just_created_worktree_branch_keeps_its_worktree(self, repo: Path) -> None:
        path = repo.parent / "wt-fresh"
        _git(repo, "worktree", "add", "-q", "-b", "fresh", str(path), "main")
        report = clean_sweep(repo, _CONFIG, dry_run=False)
        assert report.deleted == ()
        assert report.removed_worktrees == ()
        assert path.exists()

    def test_the_record_says_just_created(self, repo: Path) -> None:
        _git(repo, "branch", "fresh")
        record = build_inventory(repo, _CONFIG).records["fresh"]
        assert record.reason is not None
        assert "just created" in record.reason

    def test_past_the_grace_window_it_is_merged_and_swept(self, repo: Path) -> None:
        _git(repo, "branch", "stale")
        _age_creation(repo, "stale", hours=25)
        record = build_inventory(repo, _CONFIG).records["stale"]
        assert record.state == BranchState.MERGED_DEFAULT
        report = clean_sweep(repo, _CONFIG, dry_run=False)
        assert report.deleted == ("stale",)
        assert "stale" not in _branches(repo)

    def test_inside_the_window_it_is_still_open(self, repo: Path) -> None:
        _git(repo, "branch", "recent")
        _age_creation(repo, "recent", hours=23)
        record = build_inventory(repo, _CONFIG).records["recent"]
        assert record.state != BranchState.MERGED_DEFAULT

    def test_the_window_is_configurable(self, repo: Path) -> None:
        _git(repo, "branch", "recent")
        _age_creation(repo, "recent", hours=3)
        config = BranchesConfig(default="main", unstarted_grace_hours=2)
        assert build_inventory(repo, config).records["recent"].state == BranchState.MERGED_DEFAULT

    def test_a_branch_that_did_work_and_was_merged_is_merged(self, repo: Path) -> None:
        _git(repo, "checkout", "-q", "-b", "done")
        _commit(repo, "work")
        _git(repo, "checkout", "-q", "main")
        _git(repo, "merge", "-q", "--no-ff", "-m", "merge done", "done")
        record = build_inventory(repo, _CONFIG).records["done"]
        assert record.state == BranchState.MERGED_DEFAULT

    def test_a_missing_reflog_keeps_the_branch_open(self, repo: Path) -> None:
        _git(repo, "branch", "bare")
        _reflog(repo, "bare").unlink()
        record = build_inventory(repo, _CONFIG).records["bare"]
        assert record.state != BranchState.MERGED_DEFAULT
        report = clean_sweep(repo, _CONFIG, dry_run=False)
        assert report.deleted == ()


def test_the_grace_window_must_be_at_least_one_hour() -> None:
    with pytest.raises(ValueError):
        BranchesConfig(unstarted_grace_hours=0)
