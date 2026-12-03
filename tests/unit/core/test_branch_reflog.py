"""The reflog reading the stop guard and the branch inventory share."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.branch_reflog import (
    ReflogEntry,
    ReflogUnreadableError,
    Unstarted,
    created_at,
    judge_unstarted,
    made_commits,
    never_worked,
    parse_reflog,
    read_reflog_file,
    reflog_args,
    uses_reftable,
    worktree_created_at,
)


@dataclass
class _Out:
    returncode: int
    stdout: str


_CREATED = "refs/heads/x@{1000}\tbranch: Created from main"
_COMMIT = "refs/heads/x@{2000}\tcommit: work"
_GRACE = 100


class TestParse:
    def test_none_and_failure_are_unreadable(self) -> None:
        assert parse_reflog(None) is None
        assert parse_reflog(_Out(1, "")) is None

    def test_empty_output_is_an_empty_reflog(self) -> None:
        assert parse_reflog(_Out(0, "")) == ()

    def test_entries_carry_time_and_subject(self) -> None:
        entries = parse_reflog(_Out(0, f"{_COMMIT}\n{_CREATED}\n"))
        assert entries == (
            ReflogEntry(2000, "commit: work"),
            ReflogEntry(1000, "branch: Created from main"),
        )

    def test_a_line_with_no_time_is_unreadable(self) -> None:
        assert parse_reflog(_Out(0, "x\tsubject")) is None

    def test_args_name_the_branch_ref(self) -> None:
        assert "refs/heads/a/b" in reflog_args("a/b")


class TestStopGuardPredicate:
    def test_never_worked(self) -> None:
        created = ReflogEntry(1, "branch: Created from main")
        assert never_worked((created,))
        assert not never_worked(())
        assert not never_worked((ReflogEntry(2, "commit: x"), created))
        assert not never_worked((ReflogEntry(1, ""),))
        assert not never_worked((ReflogEntry(2, "rebase (finish): refs/heads/x onto y"), created))

    def test_created_at_is_the_oldest_entry(self) -> None:
        assert created_at((ReflogEntry(2, "a"), ReflogEntry(1, "b"))) == 1
        assert created_at(()) is None


class TestMadeCommits:
    def test_commit_shapes_are_work(self) -> None:
        for subject in (
            "commit: x",
            "commit (initial): x",
            "commit (amend): x",
            "commit (merge): x",
            "cherry-pick: x",
            "revert: x",
            "merge feat: Merge made by the 'ort' strategy.",
            "pull: Merge made by the 'ort' strategy.",
        ):
            assert made_commits((ReflogEntry(1, subject),)), subject

    def test_everything_else_is_not_work(self) -> None:
        for subject in (
            "branch: Created from main",
            "branch: Reset to main",
            "Branch: renamed refs/heads/a to refs/heads/b",
            "reset: moving to main",
            "merge main: Fast-forward",
            "pull: Fast-forward",
            "rebase (finish): refs/heads/x onto abc",
            "something unknown",
            "",
        ):
            assert not made_commits((ReflogEntry(1, subject),)), subject


class TestJudgeUnstarted:
    @staticmethod
    def _judge(
        entries: tuple[ReflogEntry, ...] | None,
        now: float,
        fallback: int | None = None,
    ) -> Unstarted:
        def aged() -> int | None:
            return fallback

        return judge_unstarted(entries, now=now, grace_seconds=_GRACE, fallback_created=aged)

    def test_fresh_creation_is_unstarted(self) -> None:
        created = (ReflogEntry(1000, "branch: Created from main"),)
        assert self._judge(created, 1050) == Unstarted.YES
        assert self._judge(created, 1100) == Unstarted.NO

    def test_work_is_never_unstarted(self) -> None:
        entries = (ReflogEntry(2000, "commit: w"), ReflogEntry(1000, "branch: Created from m"))
        assert self._judge(entries, 1050) == Unstarted.NO

    def test_a_rebase_of_an_empty_branch_is_still_unstarted(self) -> None:
        entries = (ReflogEntry(1040, "rebase (finish): x"), ReflogEntry(1000, "branch: Created"))
        assert self._judge(entries, 1050) == Unstarted.YES

    def test_an_unreadable_reflog_is_unknown(self) -> None:
        assert self._judge(None, 10**9) == Unstarted.UNKNOWN

    def test_an_empty_reflog_is_aged_by_the_fallback(self) -> None:
        assert self._judge((), 1050, fallback=1000) == Unstarted.YES
        assert self._judge((), 1100, fallback=1000) == Unstarted.NO

    def test_an_empty_reflog_with_no_fallback_is_unknown(self) -> None:
        assert self._judge((), 10**9) == Unstarted.UNKNOWN


class TestReflogFile:
    def _write(self, common: Path, name: str, text: str) -> None:
        path = common / "logs" / "refs" / "heads" / name
        path.parent.mkdir(parents=True)
        path.write_text(text, encoding="utf-8")

    def test_entries_come_newest_first(self, tmp_path: Path) -> None:
        zero = "0" * 40
        one = "1" * 40
        self._write(
            tmp_path,
            "a/b",
            f"{zero} {one} T U <t@e.com> 1000 +0000\tbranch: Created from main\n"
            f"{one} {one} T U <t@e.com> 2000 -0500\tcommit: work\n",
        )
        assert read_reflog_file(tmp_path, "a/b") == (
            ReflogEntry(2000, "commit: work"),
            ReflogEntry(1000, "branch: Created from main"),
        )

    def test_a_missing_file_is_an_empty_reflog(self, tmp_path: Path) -> None:
        assert read_reflog_file(tmp_path, "nope") == ()

    def test_an_unreadable_path_raises(self, tmp_path: Path) -> None:
        (tmp_path / "logs" / "refs" / "heads" / "dir").mkdir(parents=True)
        with pytest.raises(ReflogUnreadableError):
            read_reflog_file(tmp_path, "dir")

    def test_a_malformed_line_raises(self, tmp_path: Path) -> None:
        self._write(tmp_path, "bad", "not a reflog line\n")
        with pytest.raises(ReflogUnreadableError):
            read_reflog_file(tmp_path, "bad")

    def test_reftable_is_detected(self, tmp_path: Path) -> None:
        assert not uses_reftable(tmp_path)
        (tmp_path / "reftable").mkdir()
        assert uses_reftable(tmp_path)


class TestWorktreeCreatedAt:
    def test_the_admin_entry_gitdir_file_gives_the_time(self, tmp_path: Path) -> None:
        admin = tmp_path / "common" / "worktrees" / "wt"
        admin.mkdir(parents=True)
        (admin / "gitdir").write_text("x\n", encoding="utf-8")
        os.utime(admin / "gitdir", (5000, 5000))
        tree = tmp_path / "wt"
        tree.mkdir()
        (tree / ".git").write_text(f"gitdir: {admin}\n", encoding="utf-8")
        assert worktree_created_at(tree) == 5000

    def test_a_main_checkout_or_missing_link_has_no_time(self, tmp_path: Path) -> None:
        (tmp_path / ".git").mkdir()
        assert worktree_created_at(tmp_path) is None
        assert worktree_created_at(tmp_path / "absent") is None
