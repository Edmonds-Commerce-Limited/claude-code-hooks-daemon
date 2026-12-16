"""A ledgered branch the default holds is released from the ledger on every cleanup route.

A ledgered branch is never a delete candidate, so each route first clears the entries
of branches proven merged (ancestry into the default), and only then judges the rest.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import active_wip
from claude_code_hooks_daemon.core.active_wip import (
    ActiveWipError,
    WriteResult,
    active_wip_entries,
)
from claude_code_hooks_daemon.core.active_wip import add_active_wip as _add_active_wip
from claude_code_hooks_daemon.core.branch_cleanup import (
    clean_sweep,
    clear_merged_ledger_entries,
    delete_if_merged,
)

_CONFIG = BranchesConfig()


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def add_active_wip(repo: Path, name: str, seat: str, reason: str) -> WriteResult:
    """Ledger ``name`` as it was BEFORE its work: its tip is put back one commit while added.

    The ledger records the tip at add time; a branch already carrying its work would
    otherwise look like one that never moved.
    """
    ref = f"refs/heads/{name}"
    tip = _git(repo, "rev-parse", ref)
    parent = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--verify", "--quiet", f"{tip}^"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    if parent:
        _git(repo, "update-ref", ref, parent)
    try:
        return _add_active_wip(repo, name, seat, reason)
    finally:
        _git(repo, "update-ref", ref, tip)


def _ledgered(repo: Path) -> list[str]:
    return [entry.branch for entry in active_wip_entries(repo)]


def _has(repo: Path, name: str) -> bool:
    found = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--verify", "--quiet", f"refs/heads/{name}"],
        capture_output=True,
        text=True,
        check=False,
    )
    return found.returncode == 0


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    root = tmp_path / "repo"
    _git(tmp_path, "clone", "-q", str(remote), str(root))
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _git(root, "config", "commit.gpgsign", "false")
    _git(root, "checkout", "-q", "-b", "main")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    _git(root, "push", "-q", "-u", "origin", "main")
    _git(root, "remote", "set-head", "origin", "main")
    return root


def _branch(repo: Path, name: str, *, merged: bool) -> None:
    tree = _git(repo, "rev-parse", "main^{tree}")
    tip = _git(repo, "commit-tree", tree, "-p", _git(repo, "rev-parse", "main"), "-m", name)
    _git(repo, "update-ref", f"refs/heads/{name}", tip)
    _git(repo, "push", "-q", "origin", f"{name}:{name}")
    if merged:
        _git(repo, "merge", "-q", "--no-ff", "-m", f"merge {name}", name)
        _git(repo, "push", "-q", "origin", "main")


class TestClearMergedLedgerEntries:
    def test_a_merged_ledgered_branch_is_cleared(self, repo: Path) -> None:
        _branch(repo, "done", merged=True)
        add_active_wip(repo, "done", "seat-a", "was in progress")

        assert clear_merged_ledger_entries(repo, _CONFIG, ["done"]) == []
        assert _ledgered(repo) == []

    def test_an_unmerged_ledgered_branch_stays(self, repo: Path) -> None:
        _branch(repo, "open", merged=False)
        add_active_wip(repo, "open", "seat-a", "in progress")

        assert clear_merged_ledger_entries(repo, _CONFIG, ["open"]) == []
        assert _ledgered(repo) == ["open"]

    def test_a_failure_to_clear_is_reported_and_never_raises(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _branch(repo, "done", merged=True)
        add_active_wip(repo, "done", "seat-a", "was in progress")

        def broken(*_args: object, **_kwargs: object) -> object:
            raise ActiveWipError("the ledger cannot be written")

        monkeypatch.setattr(active_wip, "clear_active_wip", broken)

        notes = clear_merged_ledger_entries(repo, _CONFIG, ["done"])

        # The stale-entry route and the named route each report the one failed write.
        assert notes
        assert all("cannot be written" in note and "done" in note for note in notes)

    def test_no_names_reads_nothing(self, repo: Path) -> None:
        assert clear_merged_ledger_entries(repo, _CONFIG, []) == []

    def test_a_repository_without_a_remote_judges_by_the_local_default(
        self, tmp_path: Path
    ) -> None:
        root = tmp_path / "solo"
        _git(tmp_path, "init", "-q", "-b", "main", str(root))
        _git(root, "config", "user.email", "t@example.com")
        _git(root, "config", "user.name", "t")
        _git(root, "config", "commit.gpgsign", "false")
        _git(root, "commit", "-q", "--allow-empty", "-m", "root")
        _git(root, "branch", "done")
        _add_active_wip(root, "done", "seat-a", "was in progress")
        _git(root, "checkout", "-q", "done")
        _git(root, "commit", "-q", "--allow-empty", "-m", "work")
        _git(root, "checkout", "-q", "main")
        _git(root, "merge", "-q", "--no-ff", "-m", "merge done", "done")

        assert clear_merged_ledger_entries(root, _CONFIG, ["done"], default="main") == []
        assert _ledgered(root) == []


class TestSweepClearsMergedEntries:
    def test_the_sweep_clears_a_merged_entry_then_deletes_the_branch(self, repo: Path) -> None:
        _branch(repo, "done", merged=True)
        add_active_wip(repo, "done", "seat-a", "was in progress")

        report = clean_sweep(repo, _CONFIG, dry_run=False, live_check=lambda _n, _t: None)

        assert _ledgered(repo) == []
        assert "done" in report.deleted
        assert not _has(repo, "done")

    def test_a_preview_clears_nothing(self, repo: Path) -> None:
        _branch(repo, "done", merged=True)
        add_active_wip(repo, "done", "seat-a", "was in progress")

        clean_sweep(repo, _CONFIG, dry_run=True)

        assert _ledgered(repo) == ["done"]

    def test_a_fresh_ledgered_branch_at_the_default_tip_is_kept(self, repo: Path) -> None:
        _git(repo, "branch", "fresh", "main")
        _git(repo, "push", "-q", "origin", "fresh:fresh")
        _add_active_wip(repo, "fresh", "seat-a", "just started")

        clean_sweep(repo, _CONFIG, dry_run=False, live_check=lambda _n, _t: None)
        delete_if_merged(repo, "fresh", config=_CONFIG, default="main")

        assert _ledgered(repo) == ["fresh"]
        assert _has(repo, "fresh")

    def test_an_unmerged_ledgered_branch_stays_on_the_ledger_and_on_disk(self, repo: Path) -> None:
        _branch(repo, "open", merged=False)
        add_active_wip(repo, "open", "seat-a", "in progress")

        clean_sweep(repo, _CONFIG, dry_run=False)

        assert _ledgered(repo) == ["open"]
        assert _has(repo, "open")


class TestDeleteIfMergedClearsTheEntry:
    def test_a_merged_ledgered_branch_is_cleared_and_deleted(self, repo: Path) -> None:
        _branch(repo, "done", merged=True)
        add_active_wip(repo, "done", "seat-a", "was in progress")

        report = delete_if_merged(repo, "done", config=_CONFIG, default="main")

        assert _ledgered(repo) == []
        assert report.deleted == ("done",)

    def test_an_unmerged_ledgered_branch_is_kept(self, repo: Path) -> None:
        _branch(repo, "open", merged=False)
        add_active_wip(repo, "open", "seat-a", "in progress")

        report = delete_if_merged(repo, "open", config=_CONFIG, default="main")

        assert report.deleted == ()
        assert _ledgered(repo) == ["open"]
