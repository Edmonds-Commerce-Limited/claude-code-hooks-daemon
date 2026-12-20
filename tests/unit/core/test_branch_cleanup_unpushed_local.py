"""``branch-sweep --clean --remote`` keeps a remote branch whose local copy is ahead (#995).

A land flow seeds a remote branch at a protected line's tip, then commits the work
meant for it locally before pushing. The seeded remote branch is trivially proven
merged into that line, but deleting it breaks the push of the work: a local branch
that tracks it (by name or by upstream) and holds commits the remote does not is
proof the remote branch is in use. A local copy level with or behind the remote
holds nothing unpushed, so the merged remote is still cleaned.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig, BranchMergedConfig
from claude_code_hooks_daemon.core.branch_cleanup import (
    CleanupReport,
    _unpushed_local_work,
    clean_sweep,
)
from tests.conftest import HERMETIC_GIT_EMAIL
from tests.support.git_fixtures import git_setup_timeout

_CONFIG = BranchesConfig(default="main", merged=BranchMergedConfig(max_age_days=7))


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=git_setup_timeout(),
    ).stdout.strip()


@pytest.fixture
def bare(tmp_path: Path) -> Path:
    path = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(path))
    return path


@pytest.fixture
def repo(tmp_path: Path, bare: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", HERMETIC_GIT_EMAIL)
    _git(root, "config", "user.name", "Tess")
    (root / ".gitignore").write_text("untracked/\n", encoding="utf-8")
    _git(root, "add", ".gitignore")
    _git(root, "commit", "-q", "-m", "root")
    _git(root, "remote", "add", "origin", str(bare))
    _git(root, "push", "-q", "origin", "main")
    return root


def _commit(repo: Path, name: str) -> None:
    filename = f"{name.replace('/', '-')}.txt"
    (repo / filename).write_text(f"{name}\n", encoding="utf-8")
    _git(repo, "add", filename)
    _git(repo, "commit", "-q", "-m", f"Add {filename}")


def _seed_at_main(repo: Path, name: str) -> None:
    """Seed ``name`` on the remote at main's tip and fetch it, as a land flow does."""
    _git(repo, "push", "-q", "origin", f"main:refs/heads/{name}")
    _git(repo, "fetch", "-q", "origin")


def _work_on(repo: Path, local: str, remote_branch: str) -> None:
    """A local ``local`` tracking ``origin/<remote_branch>``, one unpushed commit ahead."""
    _git(repo, "switch", "-q", "-c", local, "--track", f"origin/{remote_branch}")
    _commit(repo, local)
    _git(repo, "switch", "-q", "main")


def _sweep(repo: Path) -> CleanupReport:
    return clean_sweep(repo, _CONFIG, dry_run=False, remote=True)


def _remote_heads(bare: Path) -> set[str]:
    out = _git(bare, "for-each-ref", "--format=%(refname:short)", "refs/heads")
    return set(out.splitlines())


class TestASeededRemoteWithUnpushedLocalWorkIsKept:
    def test_the_same_named_local_ahead_keeps_the_remote(self, repo: Path, bare: Path) -> None:
        # The issue's own reproduction. The name's unmerged local copy already makes the
        # inventory record unclean, so this pins that it stays kept.
        _seed_at_main(repo, "seedx")
        _work_on(repo, "seedx", "seedx")
        report = _sweep(repo)
        assert "seedx" in _remote_heads(bare)
        assert "origin/seedx" not in report.deleted_remote

    def test_a_local_of_another_name_tracking_it_keeps_the_remote(
        self, repo: Path, bare: Path
    ) -> None:
        _seed_at_main(repo, "land/seedy")
        _work_on(repo, "work-for-seedy", "land/seedy")
        report = _sweep(repo)
        assert "land/seedy" in _remote_heads(bare)
        assert "origin/land/seedy" not in report.deleted_remote
        assert any(
            line.startswith("origin/land/seedy:")
            and "`work-for-seedy` holds commits not yet pushed" in line
            for line in report.skipped
        )


class TestTheCheckItself:
    """``_unpushed_local_work`` on its own, so it does not rely on the inventory's state."""

    def test_a_tag_of_the_same_name_does_not_hide_the_local(self, repo: Path) -> None:
        # `%(refname:short)` prints `heads/seedx` once a tag `seedx` exists.
        _seed_at_main(repo, "seedx")
        tip = _git(repo, "rev-parse", "refs/remotes/origin/seedx")
        _git(repo, "switch", "-q", "-c", "seedx", "--no-track", "origin/seedx")
        _commit(repo, "seedx")
        _git(repo, "switch", "-q", "main")
        _git(repo, "update-ref", "refs/tags/seedx", "main")
        assert set(_unpushed_local_work(repo, "origin", {"seedx": tip})) == {"seedx"}

    def test_a_level_local_is_not_in_use(self, repo: Path) -> None:
        _seed_at_main(repo, "level")
        tip = _git(repo, "rev-parse", "refs/remotes/origin/level")
        _git(repo, "branch", "-q", "--track", "level", "origin/level")
        assert _unpushed_local_work(repo, "origin", {"level": tip}) == {}


class TestAMergedRemoteWithNothingUnpushedIsStillCleaned:
    def test_a_local_level_with_the_remote_does_not_keep_it(self, repo: Path, bare: Path) -> None:
        _git(repo, "switch", "-q", "-c", "done")
        _commit(repo, "done")
        _git(repo, "push", "-q", "-u", "origin", "done")
        _git(repo, "switch", "-q", "main")
        _git(repo, "merge", "--no-ff", "-q", "-m", "Merge done", "done")
        _git(repo, "push", "-q", "origin", "main")
        report = _sweep(repo)
        assert "done" not in _remote_heads(bare)
        assert "origin/done" in report.deleted_remote

    def test_a_local_behind_the_remote_does_not_keep_it(self, repo: Path, bare: Path) -> None:
        _git(repo, "switch", "-q", "-c", "behind")
        _commit(repo, "behind-1")
        _git(repo, "push", "-q", "-u", "origin", "behind")
        _commit(repo, "behind-2")
        _git(repo, "push", "-q", "origin", "behind")
        _git(repo, "switch", "-q", "main")
        _git(repo, "merge", "--no-ff", "-q", "-m", "Merge behind", "behind")
        _git(repo, "push", "-q", "origin", "main")
        _git(repo, "branch", "-q", "-f", "behind", "behind~1")
        report = _sweep(repo)
        assert "behind" not in _remote_heads(bare)
        assert "origin/behind" in report.deleted_remote
