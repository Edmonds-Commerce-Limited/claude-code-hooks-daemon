"""``clear_ledger_on_merge`` releases the entry of a branch the default holds (Plan 00665)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.core import active_wip
from claude_code_hooks_daemon.core.active_wip import (
    ActiveWipError,
    LedgerClearReport,
    WriteResult,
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


def _branch(repo: Path, name: str, *, merged: bool) -> None:
    """Make ``name`` from main; merged means the remote default then holds it."""
    _git(repo, "checkout", "-q", "-b", name, "main")
    _commit(repo, name)
    _git(repo, "checkout", "-q", "main")
    if merged:
        _git(repo, "merge", "-q", "--no-ff", "-m", f"merge {name}", name)
        _git(repo, "push", "-q", "origin", "main")


def _hold(repo: Path, *names: str) -> None:
    """Ledger each name as it was BEFORE its work (the tip is recorded at add time)."""
    for name in names:
        ref = f"refs/heads/{name}"
        found = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--verify", "--quiet", f"{ref}^"],
            capture_output=True,
            text=True,
            check=False,
        )
        tip = _git(repo, "rev-parse", "--verify", "--quiet", ref).strip() if found.stdout else ""
        if found.stdout:
            _git(repo, "update-ref", ref, found.stdout.strip())
        add_active_wip(repo, name, "seat-a", "held on purpose", remote="origin")
        if tip:
            _git(repo, "update-ref", ref, tip)


def _ledgered(repo: Path) -> set[str]:
    return {entry.branch for entry in read_active_wip(repo, remote="origin", fetch=False).entries}


class TestClearLedgerOnMerge:
    def test_a_merged_branchs_entry_is_cleared(self, repo: Path) -> None:
        _branch(repo, "release/1.0", merged=True)
        _hold(repo, "release/1.0")

        report = clear_ledger_on_merge(repo, ["release/1.0"], remote="origin")

        assert report == LedgerClearReport(cleared=("release/1.0",))
        assert _ledgered(repo) == set()

    def test_an_unmerged_branchs_entry_stays(self, repo: Path) -> None:
        _branch(repo, "release/2.0", merged=False)
        _hold(repo, "release/2.0")

        assert clear_ledger_on_merge(repo, ["release/2.0"], remote="origin") == LedgerClearReport()
        assert _ledgered(repo) == {"release/2.0"}

    def test_only_the_named_entries_are_looked_at(self, repo: Path) -> None:
        _branch(repo, "release/3.0", merged=True)
        _branch(repo, "other", merged=True)
        _hold(repo, "release/3.0", "other")

        report = clear_ledger_on_merge(repo, ["release/3.0"], remote="origin")

        assert report.cleared == ("release/3.0",)
        assert _ledgered(repo) == {"other"}

    def test_a_name_that_is_not_ledgered_is_ignored(self, repo: Path) -> None:
        _branch(repo, "release/4.0", merged=True)
        assert clear_ledger_on_merge(repo, ["release/4.0"], remote="origin") == LedgerClearReport()

    def test_a_branch_with_no_tip_is_not_proven(self, repo: Path) -> None:
        _hold(repo, "gone")
        assert clear_ledger_on_merge(repo, ["gone"], remote="origin") == LedgerClearReport()
        assert _ledgered(repo) == {"gone"}

    def test_the_callers_proof_cannot_widen_the_ancestry_requirement(self, repo: Path) -> None:
        _branch(repo, "squashed", merged=False)
        _hold(repo, "squashed")

        report = clear_ledger_on_merge(
            repo, ["squashed"], remote="origin", is_merged=lambda _name: True
        )

        assert report.cleared == ()
        assert _ledgered(repo) == {"squashed"}

    def test_the_callers_proof_can_hold_a_merged_branch_back(self, repo: Path) -> None:
        _branch(repo, "release/7.0", merged=True)
        _hold(repo, "release/7.0")

        report = clear_ledger_on_merge(
            repo, ["release/7.0"], remote="origin", is_merged=lambda _name: False
        )

        assert report.cleared == ()
        assert _ledgered(repo) == {"release/7.0"}

    def test_an_unknown_default_clears_nothing_and_says_so(self, repo: Path) -> None:
        _branch(repo, "release/5.0", merged=True)
        _hold(repo, "release/5.0")

        report = clear_ledger_on_merge(
            repo, ["release/5.0"], remote="origin", default_ref="refs/remotes/origin/nope"
        )

        assert report.cleared == ()
        assert len(report.problems) == 1
        assert _ledgered(repo) == {"release/5.0"}

    def test_a_ledger_failure_is_reported_and_the_other_names_continue(self, repo: Path) -> None:
        _branch(repo, "release/6.0", merged=True)
        _branch(repo, "release/6.1", merged=True)
        _hold(repo, "release/6.0", "release/6.1")
        real = active_wip.clear_active_wip

        def flaky(
            repo_: Path,
            branch: str,
            by: str,
            *,
            remote: str | None = None,
            expected_tip: str | None = None,
        ) -> WriteResult:
            if branch == "release/6.0":
                raise ActiveWipError("ledger locked")
            return real(repo_, branch, by, remote=remote, expected_tip=expected_tip)

        with patch.object(active_wip, "clear_active_wip", flaky):
            report = clear_ledger_on_merge(repo, ["release/6.0", "release/6.1"], remote="origin")

        assert report.cleared == ("release/6.1",)
        assert len(report.problems) == 1
        assert "release/6.0" in report.problems[0]
        assert "ledger locked" in report.problems[0]
        assert _ledgered(repo) == {"release/6.0"}

    def test_a_failing_proof_is_reported_not_raised(self, repo: Path) -> None:
        _hold(repo, "x")

        def broken(_name: str) -> bool:
            raise ActiveWipError("cannot compare")

        report = clear_ledger_on_merge(repo, ["x"], remote="origin", is_merged=broken)

        assert report.cleared == ()
        assert "cannot compare" in report.problems[0]

    def test_no_names_does_nothing(self, repo: Path) -> None:
        assert clear_ledger_on_merge(repo, [], remote="origin") == LedgerClearReport()
