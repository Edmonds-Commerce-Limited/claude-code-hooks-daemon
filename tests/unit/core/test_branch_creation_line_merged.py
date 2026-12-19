"""A branch merged into a pushed integration line is finished work, not open work (item 15).

The owner's rule (Q33): a merge into a declared integration line such as
``release/*`` finishes a branch exactly as a merge into the default does. The pool
proved "merged" against the default alone, so every branch merged into a batch
release line stayed in the open pool and kept the cap closed until the release
itself merged.
"""

from __future__ import annotations

import subprocess
import uuid
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_creation import read_pools
from claude_code_hooks_daemon.core.branch_inventory import Pool
from tests.support.git_fixtures import age_branch_reflog, git_setup_timeout

_LINES = BranchesConfig(default="main", integration_lines=["release/*"])
_NO_LINES = BranchesConfig(default="main")


def _work_commit(repo: Path, message: str) -> None:
    """A commit that changes a file: real work, not an empty-tree commit."""
    name = f"work-{uuid.uuid4().hex}.txt"
    (repo / name).write_text(message, encoding="utf-8")
    _git(repo, "add", name)
    _git(repo, "commit", "-q", "-m", message)


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "commit.gpgsign=false", *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=git_setup_timeout(),
    ).stdout.strip()


def _work(root: Path, name: str, base: str = "main") -> None:
    _git(root, "checkout", "-q", "-b", name, base)
    (root / f"{name.replace('/', '-')}.txt").write_text(name)
    _git(root, "add", f"{name.replace('/', '-')}.txt")
    _git(root, "commit", "-q", "-m", name)
    age_branch_reflog(root, name)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """``feat`` merged into ``release/1.0``; ``other`` unmerged; main untouched."""
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    root = tmp_path / "repo"
    _git(tmp_path, "clone", "-q", str(remote), str(root))
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    (root / ".git" / "info" / "exclude").write_text("untracked/\n")
    _git(root, "checkout", "-q", "-b", "main")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    _git(root, "push", "-q", "-u", "origin", "main")
    _git(root, "remote", "set-head", "origin", "main")
    _work(root, "feat")
    _work(root, "other")
    _git(root, "checkout", "-q", "-b", "release/1.0", "main")
    _git(root, "merge", "-q", "--no-ff", "-m", "merge feat", "feat")
    _git(root, "checkout", "-q", "main")
    return root


def _open(repo: Path, config: BranchesConfig) -> set[str]:
    return {name for work in read_pools(repo, config).groups[Pool.OPEN] for name in work.names}


def test_a_branch_merged_into_a_pushed_line_leaves_the_open_pool(repo: Path) -> None:
    _git(repo, "push", "-q", "origin", "release/1.0")
    assert _open(repo, _LINES) == {"other"}


def test_a_branch_merged_into_a_pushed_line_is_in_the_merged_pool(repo: Path) -> None:
    _git(repo, "push", "-q", "origin", "release/1.0")
    merged = {name for work in read_pools(repo, _LINES).groups[Pool.MERGED] for name in work.names}
    assert "feat" in merged


def test_a_merge_into_a_line_not_yet_pushed_stays_open(repo: Path) -> None:
    """Only the remote's copy of a line proves the merge: a local-only merge can still be lost."""
    assert _open(repo, _LINES) == {"feat", "other"}


def test_a_branch_merged_into_an_undeclared_branch_stays_open(repo: Path) -> None:
    _git(repo, "push", "-q", "origin", "release/1.0")
    assert _open(repo, _NO_LINES) >= {"feat", "other"}


def test_a_branch_just_cut_from_a_pushed_line_is_open_work(repo: Path) -> None:
    """A new branch at the line's tip has no commit yet, so it is work about to start."""
    _git(repo, "push", "-q", "origin", "release/1.0")
    _git(repo, "branch", "fix/new", "origin/release/1.0")
    assert "fix/new" in _open(repo, _LINES)


def test_a_local_branch_named_like_a_line_is_never_counted(repo: Path) -> None:
    _git(repo, "push", "-q", "origin", "release/1.0")
    pools = read_pools(repo, _LINES).groups
    counted = {name for groups in pools.values() for work in groups for name in work.names}
    assert "release/1.0" not in counted


def test_a_line_on_another_remote_proves_nothing(repo: Path, tmp_path: Path) -> None:
    other = tmp_path / "other.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(other))
    _git(repo, "remote", "add", "upstream", str(other))
    _git(repo, "push", "-q", "upstream", "release/1.0")
    _git(repo, "fetch", "-q", "upstream")
    assert _open(repo, _LINES) == {"feat", "other"}


def test_a_branch_with_commits_past_the_line_stays_open(repo: Path) -> None:
    _git(repo, "push", "-q", "origin", "release/1.0")
    _git(repo, "checkout", "-q", "feat")
    _work_commit(repo, "more")
    _git(repo, "checkout", "-q", "main")
    assert "feat" in _open(repo, _LINES)
