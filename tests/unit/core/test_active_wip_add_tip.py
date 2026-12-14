"""The ledger records a branch's tip when it is added; clear-on-merge needs proof of progress."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.core import active_wip
from claude_code_hooks_daemon.core.active_wip import (
    LedgerClearReport,
    add_active_wip,
    clear_ledger_on_merge,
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
    _git(path, "remote", "set-head", "origin", "main")
    return path


def _ledgered(repo: Path) -> set[str]:
    return {entry.branch for entry in read_active_wip(repo, remote="origin", fetch=False).entries}


class TestTipRecordedAtAdd:
    def test_the_entry_carries_the_tip_of_the_branch(self, repo: Path) -> None:
        _git(repo, "branch", "feat", "main")
        add_active_wip(repo, "feat", "seat", "held", remote="origin")

        entry = read_active_wip(repo, remote="origin", fetch=False).entries[0]

        assert entry.tip == _git(repo, "rev-parse", "feat").strip()

    def test_a_branch_that_does_not_exist_yet_has_no_tip(self, repo: Path) -> None:
        add_active_wip(repo, "later", "seat", "held", remote="origin")

        assert read_active_wip(repo, remote="origin", fetch=False).entries[0].tip is None


class TestClearNeedsProgress:
    def test_a_fresh_branch_at_the_default_tip_is_not_cleared(self, repo: Path) -> None:
        _git(repo, "branch", "feat", "main")
        add_active_wip(repo, "feat", "seat", "held", remote="origin")

        assert clear_ledger_on_merge(repo, ["feat"], remote="origin") == LedgerClearReport()
        assert _ledgered(repo) == {"feat"}

    def test_a_branch_that_advanced_and_was_merged_is_cleared(self, repo: Path) -> None:
        _git(repo, "branch", "feat", "main")
        add_active_wip(repo, "feat", "seat", "held", remote="origin")
        _git(repo, "checkout", "-q", "feat")
        _commit(repo, "feat")
        _git(repo, "checkout", "-q", "main")
        _git(repo, "merge", "-q", "--no-ff", "-m", "merge feat", "feat")
        _git(repo, "push", "-q", "origin", "main")

        report = clear_ledger_on_merge(repo, ["feat"], remote="origin")

        assert report == LedgerClearReport(cleared=("feat",))
        assert _ledgered(repo) == set()

    def test_an_entry_with_no_recorded_tip_is_never_cleared(self, repo: Path) -> None:
        add_active_wip(repo, "feat", "seat", "held", remote="origin")
        _git(repo, "checkout", "-q", "-b", "feat", "main")
        _commit(repo, "feat")
        _git(repo, "checkout", "-q", "main")
        _git(repo, "merge", "-q", "--no-ff", "-m", "merge feat", "feat")
        _git(repo, "push", "-q", "origin", "main")

        assert clear_ledger_on_merge(repo, ["feat"], remote="origin") == LedgerClearReport()
        assert _ledgered(repo) == {"feat"}

    def test_a_failed_live_read_of_the_default_means_no_clear(self, repo: Path) -> None:
        _git(repo, "branch", "feat", "main")
        add_active_wip(repo, "feat", "seat", "held", remote="origin")
        _git(repo, "checkout", "-q", "feat")
        _commit(repo, "feat")
        _git(repo, "checkout", "-q", "main")
        _git(repo, "merge", "-q", "--no-ff", "-m", "merge feat", "feat")
        _git(repo, "push", "-q", "origin", "main")

        with patch.object(active_wip, "_live_default_tip", return_value=None):
            report = clear_ledger_on_merge(repo, ["feat"], remote="origin")

        assert report.cleared == ()
        assert _ledgered(repo) == {"feat"}

    def test_a_stale_tracking_ref_does_not_clear(self, repo: Path) -> None:
        _git(repo, "branch", "feat", "main")
        add_active_wip(repo, "feat", "seat", "held", remote="origin")
        _git(repo, "checkout", "-q", "feat")
        _commit(repo, "feat")
        _git(repo, "checkout", "-q", "main")
        # The local default holds feat, the remote does not: only the live remote counts.
        _git(repo, "merge", "-q", "--no-ff", "-m", "merge feat", "feat")
        _git(repo, "update-ref", "refs/remotes/origin/main", "main")

        assert clear_ledger_on_merge(repo, ["feat"], remote="origin") == LedgerClearReport()
        assert _ledgered(repo) == {"feat"}
