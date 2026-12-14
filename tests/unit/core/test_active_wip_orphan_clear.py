"""Stale ledger entries clear themselves (Plan 00665, audit item 3-7).

An entry clears when its branch is gone locally AND on the live remote, or when its live
remote tip is held by the live ``branches.default`` through a real merge. An unreadable
remote clears nothing.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.active_wip import (
    LedgerClearReport,
    add_active_wip,
    clear_orphaned_ledger_entries,
    read_active_wip,
)
from tests.conftest import HERMETIC_GIT_EMAIL


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env={**os.environ},
    ).stdout


def _commit(repo: Path, name: str) -> None:
    (repo / f"{name.replace('/', '-')}.txt").write_text(name, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", name)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-q", "-b", "main")
    _git(path, "config", "user.email", HERMETIC_GIT_EMAIL)
    _git(path, "config", "user.name", "t")
    _git(path, "remote", "add", "origin", str(origin))
    _commit(path, "base")
    _git(path, "push", "-q", "origin", "main")
    # The remote HEAD is deliberately left unset: the default comes from the config name.
    return path


def _ledger(repo: Path, name: str) -> None:
    _git(repo, "branch", name, "main")
    add_active_wip(repo, name, "seat-a", "held on purpose", remote="origin")


def _work(repo: Path, name: str, *, push: bool, merge: bool) -> None:
    _git(repo, "checkout", "-q", name)
    _commit(repo, name)
    _git(repo, "checkout", "-q", "main")
    if push:
        _git(repo, "push", "-q", "origin", name)
    if merge:
        _git(repo, "merge", "-q", "--no-ff", "-m", f"merge {name}", name)
        _git(repo, "push", "-q", "origin", "main")


def _ledgered(repo: Path) -> set[str]:
    return {entry.branch for entry in read_active_wip(repo, remote="origin", fetch=False).entries}


def _move_remote_default(repo: Path, tmp_path: Path, tip: str) -> None:
    """The remote's default becomes `trunk` at ``tip``; this clone's tracking HEAD stays `main`."""
    _git(repo, "remote", "set-head", "origin", "main")
    _git(repo, "push", "-q", "origin", f"{tip}:refs/heads/trunk")
    _git(tmp_path / "origin.git", "symbolic-ref", "HEAD", "refs/heads/trunk")


class TestMergedClearJudgesTheLiveDefault:
    """The caller's default may come from a stale tracking HEAD: the live remote HEAD wins."""

    def test_a_default_that_moved_on_the_remote_does_not_clear_what_it_lacks(
        self, repo: Path, tmp_path: Path
    ) -> None:
        from claude_code_hooks_daemon.config.models import BranchesConfig
        from claude_code_hooks_daemon.core.branch_cleanup import clear_merged_ledger_entries

        _ledger(repo, "feat")
        _work(repo, "feat", push=True, merge=True)
        _move_remote_default(repo, tmp_path, "main^1")

        clear_merged_ledger_entries(
            repo, BranchesConfig(remote="origin"), ["feat"], default="main"
        )

        assert _ledgered(repo) == {"feat"}

    def test_a_default_that_moved_on_the_remote_clears_what_it_holds(
        self, repo: Path, tmp_path: Path
    ) -> None:
        from claude_code_hooks_daemon.config.models import BranchesConfig
        from claude_code_hooks_daemon.core.branch_cleanup import clear_merged_ledger_entries

        _ledger(repo, "feat")
        _work(repo, "feat", push=True, merge=True)
        _move_remote_default(repo, tmp_path, "main")
        _git(repo, "push", "-q", "-f", "origin", "main^1:refs/heads/main")

        problems = clear_merged_ledger_entries(
            repo, BranchesConfig(remote="origin"), ["feat"], default="main"
        )

        assert problems == []
        assert _ledgered(repo) == set()

    def test_an_unreadable_remote_clears_nothing(self, repo: Path, tmp_path: Path) -> None:
        from claude_code_hooks_daemon.config.models import BranchesConfig
        from claude_code_hooks_daemon.core.branch_cleanup import clear_merged_ledger_entries

        _ledger(repo, "feat")
        _work(repo, "feat", push=True, merge=True)
        _git(repo, "remote", "set-url", "origin", str(tmp_path / "no-such-remote.git"))

        clear_merged_ledger_entries(
            repo, BranchesConfig(remote="origin"), ["feat"], default="main"
        )

        assert _ledgered(repo) == {"feat"}


class TestOrphanedEntriesClear:
    def test_gone_here_and_on_the_remote_is_not_cleared_and_still_counts(self, repo: Path) -> None:
        # Another clone may hold the branch unpushed: the ledger is shared by design.
        _ledger(repo, "topic")
        _git(repo, "branch", "-D", "topic")

        report = clear_orphaned_ledger_entries(repo, remote="origin", default="main")

        assert report == LedgerClearReport()
        assert _ledgered(repo) == {"topic"}

    def test_the_auto_default_resolves_to_the_live_remote_default(self, repo: Path) -> None:
        _ledger(repo, "topic")
        _work(repo, "topic", push=True, merge=True)
        _git(repo, "branch", "-D", "topic")

        report = clear_orphaned_ledger_entries(repo, remote="origin", default="auto")

        assert report.cleared == ("topic",)
        assert _ledgered(repo) == set()

    def test_the_default_config_clears_a_merged_entry_through_the_shared_route(
        self, repo: Path
    ) -> None:
        from claude_code_hooks_daemon.config.models import BranchesConfig
        from claude_code_hooks_daemon.core.branch_cleanup import clear_merged_ledger_entries

        _ledger(repo, "topic")
        _work(repo, "topic", push=True, merge=True)
        _git(repo, "branch", "-D", "topic")
        config = BranchesConfig(remote="origin")
        assert config.default == "auto"

        assert clear_merged_ledger_entries(repo, config, []) == []
        assert _ledgered(repo) == set()

    def test_remote_only_branch_merged_into_the_live_default(self, repo: Path) -> None:
        _ledger(repo, "topic")
        _work(repo, "topic", push=True, merge=True)
        _git(repo, "branch", "-D", "topic")

        report = clear_orphaned_ledger_entries(repo, remote="origin", default="main")

        assert report.cleared == ("topic",)
        assert _ledgered(repo) == set()

    def test_the_default_comes_from_the_config_not_the_remote_head(self, repo: Path) -> None:
        _ledger(repo, "topic")
        _work(repo, "topic", push=True, merge=True)
        _git(repo, "branch", "-D", "topic")
        _git(repo, "push", "-q", "origin", "main:other")
        _git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/other")

        report = clear_orphaned_ledger_entries(repo, remote="origin", default="main")

        assert report.cleared == ("topic",)


class TestTheCleanupRoutesClearThem:
    def test_the_shared_route_keeps_a_gone_entry_with_no_names(self, repo: Path) -> None:
        from claude_code_hooks_daemon.config.models import BranchesConfig
        from claude_code_hooks_daemon.core.branch_cleanup import clear_merged_ledger_entries

        _ledger(repo, "topic")
        _git(repo, "branch", "-D", "topic")

        notes = clear_merged_ledger_entries(repo, BranchesConfig(remote="origin"), [])

        assert notes == []
        assert _ledgered(repo) == {"topic"}


class TestLiveEntriesStay:
    def test_a_branch_live_on_the_remote_and_unmerged(self, repo: Path) -> None:
        _ledger(repo, "topic")
        _work(repo, "topic", push=True, merge=False)
        _git(repo, "branch", "-D", "topic")

        assert clear_orphaned_ledger_entries(repo, remote="origin", default="main") == (
            LedgerClearReport()
        )
        assert _ledgered(repo) == {"topic"}

    def test_a_local_branch_stays_even_when_merged_locally(self, repo: Path) -> None:
        _ledger(repo, "topic")
        _work(repo, "topic", push=False, merge=True)

        assert clear_orphaned_ledger_entries(repo, remote="origin", default="main") == (
            LedgerClearReport()
        )
        assert _ledgered(repo) == {"topic"}

    def test_a_remote_branch_at_the_default_mainline_is_not_a_merge(self, repo: Path) -> None:
        _ledger(repo, "topic")
        _git(repo, "push", "-q", "origin", "topic")
        _git(repo, "branch", "-D", "topic")

        assert clear_orphaned_ledger_entries(repo, remote="origin", default="main") == (
            LedgerClearReport()
        )
        assert _ledgered(repo) == {"topic"}

    def test_an_unreadable_remote_clears_nothing(self, repo: Path, tmp_path: Path) -> None:
        _ledger(repo, "topic")
        _git(repo, "branch", "-D", "topic")
        _git(repo, "remote", "set-url", "origin", str(tmp_path / "missing.git"))

        report = clear_orphaned_ledger_entries(repo, remote="origin", default="main")

        assert report.cleared == ()
        assert _ledgered(repo) == {"topic"}
