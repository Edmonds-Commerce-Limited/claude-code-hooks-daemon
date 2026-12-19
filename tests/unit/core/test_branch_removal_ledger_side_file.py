"""A removal never dirties a tracked removal ledger (#846).

Where a project tracks ``.claude/branch-removals.jsonl``, the daemon's own appends used
to change the tracked file, so the next ``git switch`` to a branch holding another
version of it was refused. The daemon now appends to an untracked side-file in the same
record format, and every reader merges both, a record present in both counted once.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.constants import HookInputField
from claude_code_hooks_daemon.core.branch_reject import (
    LedgerLine,
    append_ledger,
    ledger_side_file,
    pending_side_records,
    read_ledger,
)
from claude_code_hooks_daemon.handlers.session_start.branch_sweep import BranchSweepHandler
from tests.support.git_fixtures import git_setup_timeout

LEDGER = ".claude/branch-removals.jsonl"
_ROOT = "claude_code_hooks_daemon.handlers.session_start.branch_sweep.ProjectContext.project_root"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=git_setup_timeout(),
    ).stdout


def _line(branch: str) -> LedgerLine:
    return LedgerLine(
        branch=branch,
        tip="1" * 40,
        default_sha="2" * 40,
        verdict_ids=(f"verdict-{branch}",),
        reviewer_agent_ids=("r1",),
        reviewer_models=("opus",),
        reply_sha256s=("a" * 64,),
        removed_at=1_700_000_000.0,
        reasons="holds no value",
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _git(root, "config", "commit.gpgsign", "false")
    (root / ".git" / "info" / "exclude").write_text("untracked/\n")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    return root


def _track_ledger(repo: Path) -> Path:
    """Commit a ledger on main, and a different version of it on ``other``."""
    ledger = repo / LEDGER
    ledger.parent.mkdir(parents=True)
    append_ledger(ledger, _line("committed-on-main"))
    _git(repo, "add", LEDGER)
    _git(repo, "commit", "-q", "-m", "track the ledger")
    _git(repo, "switch", "-q", "-c", "other")
    with ledger.open("a", encoding="utf-8") as handle:
        handle.write(ledger.read_text(encoding="utf-8").replace("committed-on-main", "other"))
    _git(repo, "commit", "-q", "-am", "the other branch's ledger")
    _git(repo, "switch", "-q", "main")
    return ledger


class TestATrackedLedger:
    def test_a_removal_leaves_the_tree_clean_and_a_switch_succeeds(self, repo: Path) -> None:
        ledger = _track_ledger(repo)
        committed = ledger.read_text(encoding="utf-8")
        append_ledger(ledger, _line("removed-now"))
        assert ledger.read_text(encoding="utf-8") == committed
        assert _git(repo, "status", "--porcelain") == ""
        _git(repo, "switch", "-q", "other")
        _git(repo, "switch", "-q", "main")
        assert [line.branch for line in read_ledger(ledger)] == [
            "committed-on-main",
            "removed-now",
        ]

    def test_the_side_file_holds_the_record_in_the_ledger_format(self, repo: Path) -> None:
        ledger = _track_ledger(repo)
        append_ledger(ledger, _line("removed-now"))
        side = ledger_side_file(ledger)
        assert side is not None
        assert side.parent == repo / "untracked"
        assert [line.branch for line in read_ledger(side)] == ["removed-now"]

    def test_pending_records_are_counted_until_the_ledger_holds_them(self, repo: Path) -> None:
        ledger = _track_ledger(repo)
        assert pending_side_records(ledger) == 0
        append_ledger(ledger, _line("removed-now"))
        assert pending_side_records(ledger) == 1
        side = ledger_side_file(ledger)
        assert side is not None
        with ledger.open("a", encoding="utf-8") as handle:
            handle.write(side.read_text(encoding="utf-8"))
        assert pending_side_records(ledger) == 0


class TestAnUntrackedLedger:
    def test_the_default_appends_to_the_ledger_itself(self, repo: Path) -> None:
        ledger = repo / LEDGER
        append_ledger(ledger, _line("removed-now"))
        assert ledger_side_file(ledger) is None
        assert [line.branch for line in read_ledger(ledger)] == ["removed-now"]
        assert not (repo / "untracked").exists()

    def test_a_ledger_outside_any_repository_appends_to_itself(self, tmp_path: Path) -> None:
        ledger = tmp_path / "loose" / "branch-removals.jsonl"
        append_ledger(ledger, _line("removed-now"))
        assert [line.branch for line in read_ledger(ledger)] == ["removed-now"]


class TestSessionStartSaysPendingRecordsOnce:
    def _lines(self, repo: Path, tmp_path: Path, source: str) -> list[str]:
        handler = BranchSweepHandler()
        handler._untracked_override = tmp_path / "daemon-untracked"
        payload = {
            HookInputField.HOOK_EVENT_NAME: "SessionStart",
            HookInputField.SESSION_ID: "sess-846",
            "source": source,
        }
        with patch(_ROOT, return_value=repo):
            return handler._ledger_side_lines(payload)

    def test_it_names_the_records_once_per_change(self, repo: Path, tmp_path: Path) -> None:
        ledger = _track_ledger(repo)
        assert self._lines(repo, tmp_path, "startup") == []
        append_ledger(ledger, _line("removed-now"))
        first = self._lines(repo, tmp_path, "startup")
        assert len(first) == 1
        assert "1 record" in first[0] and "branch-removals.pending.jsonl" in first[0]
        assert self._lines(repo, tmp_path, "resume") == []
        assert self._lines(repo, tmp_path, "compact") == first
        append_ledger(ledger, _line("removed-later"))
        assert "2 record" in self._lines(repo, tmp_path, "resume")[0]


class TestReadersDedupe:
    def test_a_record_in_both_files_is_read_once(self, repo: Path) -> None:
        ledger = _track_ledger(repo)
        append_ledger(ledger, _line("removed-now"))
        side = ledger_side_file(ledger)
        assert side is not None
        with ledger.open("a", encoding="utf-8") as handle:
            handle.write(side.read_text(encoding="utf-8"))
        assert [line.branch for line in read_ledger(ledger)] == [
            "committed-on-main",
            "removed-now",
        ]
