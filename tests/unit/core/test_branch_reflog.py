"""The reflog reading the stop guard and the branch inventory share."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from claude_code_hooks_daemon.core.branch_reflog import (
    ReflogEntry,
    Unstarted,
    created_at,
    judge_unstarted,
    loose_ref_mtime,
    made_commits,
    never_worked,
    parse_reflog,
    parse_reflogs,
    reflog_args,
    reflogs_args,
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
            "pull origin main: Merge made by the 'recursive' strategy.",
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
            "rebase (start): checkout abc",
            "rebase (pick): x",
            "pull --rebase (finish): refs/heads/x onto abc",
            "pull -q --rebase (finish): refs/heads/x onto abc",
            "something unknown",
            "",
        ):
            assert not made_commits((ReflogEntry(1, subject),)), subject


class TestJudgeUnstarted:
    @staticmethod
    def _judge(
        entries: tuple[ReflogEntry, ...] | None,
        now: float,
        fallback: int = 1000,
    ) -> Unstarted:
        def aged() -> int:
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

    def test_an_unlabelled_entry_is_not_work_and_ages_out(self) -> None:
        entries = (ReflogEntry(1000, ""),)
        assert self._judge(entries, 1050) == Unstarted.YES
        assert self._judge(entries, 1100) == Unstarted.NO

    def test_an_empty_or_unreadable_reflog_is_aged_by_the_fallback(self) -> None:
        for entries in ((), None):
            assert self._judge(entries, 1050, fallback=1000) == Unstarted.YES
            assert self._judge(entries, 1100, fallback=1000) == Unstarted.NO


class TestBatchReflogs:
    def test_args_name_every_ref_once(self) -> None:
        args = reflogs_args(["a", "b/c"])
        assert args[:2] == ("log", "-g")
        assert "refs/heads/a" in args and "refs/heads/b/c" in args

    def test_entries_are_attributed_by_selector_newest_first(self) -> None:
        out = _Out(
            0,
            "refs/heads/a@{2000}\tcommit: x\nrefs/heads/a@{1000}\tbranch: Created from m\n"
            "refs/heads/b/c@{1500}\t\n",
        )
        assert parse_reflogs(out) == {
            "a": (ReflogEntry(2000, "commit: x"), ReflogEntry(1000, "branch: Created from m")),
            "b/c": (ReflogEntry(1500, ""),),
        }

    def test_a_selector_may_carry_the_entry_commit(self) -> None:
        sha = "a" * 40
        out = _Out(0, f"refs/heads/a@{{1000}} {sha}\tbranch: Created from m\n")
        assert parse_reflogs(out) == {"a": (ReflogEntry(1000, "branch: Created from m", sha),)}

    def test_args_ask_for_the_entry_commit(self) -> None:
        assert "--format=%gD %H%x09%gs" in reflogs_args(["a"])

    def test_a_ref_with_no_entries_is_absent(self) -> None:
        assert parse_reflogs(_Out(0, "")) == {}

    def test_failure_or_a_line_with_no_selector_is_unreadable(self) -> None:
        assert parse_reflogs(None) is None
        assert parse_reflogs(_Out(128, "")) is None
        assert parse_reflogs(_Out(0, "garbage\tx\n")) is None


class TestLooseRefMtime:
    def test_a_loose_ref_gives_its_mtime(self, tmp_path: Path) -> None:
        ref = tmp_path / "refs" / "heads" / "a" / "b"
        ref.parent.mkdir(parents=True)
        ref.write_text("x\n", encoding="utf-8")
        os.utime(ref, (7000, 7000))
        assert loose_ref_mtime(tmp_path, "a/b") == 7000

    def test_a_packed_or_missing_ref_has_none(self, tmp_path: Path) -> None:
        assert loose_ref_mtime(tmp_path, "gone") is None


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
