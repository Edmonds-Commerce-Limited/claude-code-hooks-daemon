"""A ledgered branch counts as merged only by a real merge, judged on live remote state."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.core import active_wip
from claude_code_hooks_daemon.core.active_wip import (
    ActiveWipNotLedgered,
    LedgerClearReport,
    add_active_wip,
    clear_active_wip,
    clear_ledger_on_merge,
    read_active_wip,
    stale_ledger_reasons,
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


def _hold(repo: Path) -> None:
    _git(repo, "branch", "feat", "main")
    add_active_wip(repo, "feat", "seat", "held", remote="origin")


class TestFirstParentTipIsNotMerged:
    def test_a_fast_forwarded_branch_is_not_cleared(self, repo: Path) -> None:
        _hold(repo)
        _commit(repo, "c1")
        _git(repo, "push", "-q", "origin", "main")
        _git(repo, "branch", "-f", "feat", "main")

        assert clear_ledger_on_merge(repo, ["feat"], remote="origin") == LedgerClearReport()
        assert _ledgered(repo) == {"feat"}

    def test_a_branch_reset_to_an_older_default_commit_is_not_cleared(self, repo: Path) -> None:
        _hold(repo)
        _commit(repo, "c1")
        _commit(repo, "c2")
        _git(repo, "push", "-q", "origin", "main")
        _git(repo, "branch", "-f", "feat", "main~1")

        assert clear_ledger_on_merge(repo, ["feat"], remote="origin") == LedgerClearReport()
        assert _ledgered(repo) == {"feat"}

    def test_a_branch_merged_with_a_merge_commit_is_cleared(self, repo: Path) -> None:
        _hold(repo)
        _git(repo, "checkout", "-q", "feat")
        _commit(repo, "feat")
        _git(repo, "checkout", "-q", "main")
        _git(repo, "merge", "-q", "--no-ff", "-m", "merge feat", "feat")
        _git(repo, "push", "-q", "origin", "main")

        assert clear_ledger_on_merge(repo, ["feat"], remote="origin").cleared == ("feat",)

    def test_the_preflight_does_not_report_a_synced_branch_as_merged(self, repo: Path) -> None:
        _hold(repo)
        _commit(repo, "c1")
        _git(repo, "push", "-q", "origin", "main")
        _git(repo, "branch", "-f", "feat", "main")

        assert stale_ledger_reasons(repo, ["feat"], remote="origin") == {}

    def test_the_preflight_reports_a_really_merged_branch(self, repo: Path) -> None:
        _hold(repo)
        _git(repo, "checkout", "-q", "feat")
        _commit(repo, "feat")
        _git(repo, "checkout", "-q", "main")
        _git(repo, "merge", "-q", "--no-ff", "-m", "merge feat", "feat")
        _git(repo, "push", "-q", "origin", "main")

        assert "feat" in stale_ledger_reasons(repo, ["feat"], remote="origin")


def _merge_feat_on_origin(repo: Path) -> None:
    _hold(repo)
    _git(repo, "checkout", "-q", "feat")
    _commit(repo, "feat")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "-q", "--no-ff", "-m", "merge feat", "feat")
    _git(repo, "push", "-q", "origin", "main")


class TestPreflightJudgesMergedOnTheLiveDefault:
    def test_merged_on_the_live_default_is_reported_with_no_tracking_head(self, repo: Path) -> None:
        _merge_feat_on_origin(repo)
        _git(repo, "remote", "set-head", "origin", "--delete")
        _git(repo, "update-ref", "-d", "refs/remotes/origin/main")

        assert "merged" in stale_ledger_reasons(repo, ["feat"], remote="origin")["feat"]

    def test_merged_only_per_a_stale_tracking_ref_is_not_reported(
        self, repo: Path, tmp_path: Path
    ) -> None:
        base = _git(repo, "rev-parse", "main").strip()
        _merge_feat_on_origin(repo)
        # The remote's default goes back; this clone's tracking ref still holds the merge.
        _git(tmp_path / "origin.git", "update-ref", "refs/heads/main", base)
        assert _git(repo, "rev-parse", "refs/remotes/origin/main").strip() != base

        assert stale_ledger_reasons(repo, ["feat"], remote="origin") == {}


class TestAnUnreadableRemoteStillListsWhatIsAbsentHere:
    def test_an_absent_entry_is_listed_with_the_unread_remote_as_the_reason(
        self, repo: Path, tmp_path: Path
    ) -> None:
        _git(repo, "remote", "set-url", "origin", str(tmp_path / "no-such-remote.git"))

        reasons = stale_ledger_reasons(repo, ["ghost"], remote="origin")

        assert set(reasons) == {"ghost"}
        assert "the remote could not be read" in reasons["ghost"]
        assert "unknown" in reasons["ghost"]

    def test_nothing_is_reported_merged_and_a_held_branch_is_not_listed(
        self, repo: Path, tmp_path: Path
    ) -> None:
        _merge_feat_on_origin(repo)
        _git(repo, "remote", "set-url", "origin", str(tmp_path / "no-such-remote.git"))

        assert stale_ledger_reasons(repo, ["feat"], remote="origin") == {}


class TestClearChecksTheEntryItRead:
    def test_an_entry_changed_since_the_read_is_not_deleted(self, repo: Path) -> None:
        _hold(repo)

        with pytest.raises(ActiveWipNotLedgered):
            clear_active_wip(repo, "feat", "x", remote="origin", expected_tip="0" * 40)

        assert _ledgered(repo) == {"feat"}

    def test_an_entry_still_at_the_expected_tip_is_deleted(self, repo: Path) -> None:
        _hold(repo)
        tip = _git(repo, "rev-parse", "feat").strip()

        clear_active_wip(repo, "feat", "x", remote="origin", expected_tip=tip)

        assert _ledgered(repo) == set()


class TestLiveRemoteBranchTip:
    def _merged_locally(self, repo: Path) -> None:
        _hold(repo)
        _git(repo, "checkout", "-q", "feat")
        _commit(repo, "feat")
        _git(repo, "checkout", "-q", "main")
        _git(repo, "merge", "-q", "--no-ff", "-m", "merge feat", "feat")
        _git(repo, "push", "-q", "origin", "main")

    def test_a_remote_branch_ahead_of_the_default_blocks_the_clear(
        self, repo: Path, tmp_path: Path
    ) -> None:
        self._merged_locally(repo)
        other = tmp_path / "other"
        _git(repo, "clone", "-q", str(tmp_path / "origin.git"), str(other))
        _git(other, "config", "user.email", HERMETIC_GIT_EMAIL)
        _git(other, "config", "user.name", "t")
        _git(other, "checkout", "-q", "-b", "feat", "main")
        _commit(other, "extra")
        _git(other, "push", "-q", "origin", "feat")

        assert clear_ledger_on_merge(repo, ["feat"], remote="origin") == LedgerClearReport()
        assert _ledgered(repo) == {"feat"}

    def test_an_unreadable_remote_branch_tip_fails_closed(self, repo: Path) -> None:
        self._merged_locally(repo)

        with patch.object(active_wip, "read_live_remote", return_value=None):
            report = clear_ledger_on_merge(repo, ["feat"], remote="origin")

        assert report.cleared == ()
        assert _ledgered(repo) == {"feat"}

    def test_a_branch_absent_from_the_remote_is_judged_on_its_local_tip(self, repo: Path) -> None:
        self._merged_locally(repo)

        assert clear_ledger_on_merge(repo, ["feat"], remote="origin").cleared == ("feat",)
