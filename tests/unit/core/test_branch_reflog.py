"""The reflog reading the stop guard and the branch inventory share."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from claude_code_hooks_daemon.core.branch_reflog import (
    ReflogEntry,
    created_at,
    is_unstarted,
    never_worked,
    parse_reflog,
    reflog_args,
)


@dataclass
class _Out:
    returncode: int
    stdout: str


_CREATED = "refs/heads/x@{1000}\tbranch: Created from main"
_COMMIT = "refs/heads/x@{2000}\tcommit: work"


def _reader(out: _Out | None) -> Callable[..., _Out | None]:
    def read(_cwd: Path, *_args: str) -> _Out | None:
        return out

    return read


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

    def test_an_untimed_selector_has_no_time(self) -> None:
        assert parse_reflog(_Out(0, "x\tsubject")) == (ReflogEntry(None, "subject"),)

    def test_args_name_the_branch_ref(self) -> None:
        assert "refs/heads/a/b" in reflog_args("a/b")


class TestJudgement:
    def test_never_worked(self) -> None:
        created = ReflogEntry(1, "branch: Created from main")
        assert never_worked((created,))
        assert not never_worked(())
        assert not never_worked((ReflogEntry(2, "commit: x"), created))
        assert not never_worked((ReflogEntry(1, ""),))

    def test_created_at_is_the_oldest_entry(self) -> None:
        assert created_at((ReflogEntry(2, "a"), ReflogEntry(1, "b"))) == 1
        assert created_at(()) is None


class TestIsUnstarted:
    def _check(self, out: _Out | None, now: float, tip: int | None = None) -> bool:
        return is_unstarted(
            Path(), "x", now=now, grace_seconds=100, tip_committed_at=tip, read=_reader(out)
        )

    def test_fresh_creation_is_unstarted(self) -> None:
        assert self._check(_Out(0, _CREATED), now=1050)

    def test_old_creation_is_not(self) -> None:
        assert not self._check(_Out(0, _CREATED), now=1100)

    def test_work_is_not_unstarted_even_when_young(self) -> None:
        assert not self._check(_Out(0, f"{_COMMIT}\n{_CREATED}"), now=1050)

    def test_an_unreadable_reflog_fails_closed(self) -> None:
        assert self._check(None, now=10**9)
        assert self._check(_Out(1, ""), now=10**9, tip=0)

    def test_an_empty_reflog_is_aged_by_the_tip_commit(self) -> None:
        assert self._check(_Out(0, ""), now=1050, tip=1000)
        assert not self._check(_Out(0, ""), now=1100, tip=1000)

    def test_an_empty_reflog_with_an_unknown_tip_time_fails_closed(self) -> None:
        assert self._check(_Out(0, ""), now=10**9)

    def test_an_untimed_reflog_is_aged_by_the_tip_commit(self) -> None:
        assert not self._check(_Out(0, "x\tbranch: Created from main"), now=1100, tip=1000)
