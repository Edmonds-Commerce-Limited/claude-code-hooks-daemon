"""``branch-reject fold [--into CHECKOUT]`` (GitHub #1054).

While git tracks the removal ledger the daemon writes its records to an untracked side-file. The
verb appends them to the tracked file, in the checkout whose branch will carry them, and leaves
the commit to the caller. The side-file is never emptied: a record in both is read once.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pytest
from tests.unit.core.test_branch_removal_ledger_side_file import (
    LEDGER,
    _git,
    _line,
    repo,
)

from claude_code_hooks_daemon.core.branch_reject import (
    append_ledger,
    ledger_side_file,
    pending_side_records,
    read_ledger,
)
from claude_code_hooks_daemon.daemon.cli import build_parser, cmd_branch_reject_fold

__all__ = ["repo"]


@pytest.fixture
def ledger(repo: Path) -> Path:
    (repo / ".claude" / "hooks-daemon").mkdir(parents=True)
    (repo / ".git" / "info" / "exclude").write_text("untracked/\n.claude/hooks-daemon\n")
    path = repo / LEDGER
    append_ledger(path, _line("committed"))
    _git(repo, "add", LEDGER)
    _git(repo, "commit", "-q", "-m", "track the ledger")
    return path


def _run(
    repo: Path, capsys: pytest.CaptureFixture[str], into: Path | None = None
) -> tuple[int, str]:
    code = cmd_branch_reject_fold(argparse.Namespace(project_root=repo, into=into))
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def _branches(ledger: Path) -> list[str]:
    return [line.split('"branch": "')[1].split('"')[0] for line in ledger.read_text().splitlines()]


def test_the_waiting_records_are_appended_and_nothing_waits_any_more(
    repo: Path, ledger: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    append_ledger(ledger, _line("gone-1"))
    append_ledger(ledger, _line("gone-2"))

    code, said = _run(repo, capsys)

    assert code == 0
    assert "2 record(s)" in said
    assert "git commit" in said
    assert _branches(ledger) == ["committed", "gone-1", "gone-2"]
    assert pending_side_records(ledger) == 0
    assert [line.branch for line in read_ledger(ledger)] == ["committed", "gone-1", "gone-2"]
    side = ledger_side_file(ledger)
    assert side is not None
    assert _branches(side) == ["gone-1", "gone-2"]


def test_a_second_run_changes_nothing(
    repo: Path, ledger: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    append_ledger(ledger, _line("gone"))
    _run(repo, capsys)
    held = ledger.read_bytes()

    code, said = _run(repo, capsys)

    assert code == 0
    assert "nothing" in said
    assert ledger.read_bytes() == held


def test_a_ledger_without_a_last_newline_keeps_its_last_record_whole(
    repo: Path, ledger: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger.write_text(ledger.read_text().rstrip("\n"))
    append_ledger(ledger, _line("gone"))
    assert _run(repo, capsys)[0] == 0
    assert _branches(ledger) == ["committed", "gone"]


def test_the_records_go_to_the_named_worktree_and_the_main_checkout_stays_clean(
    repo: Path, ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    append_ledger(ledger, _line("gone"))
    worktree = tmp_path / "work"
    _git(repo, "worktree", "add", "-q", "-b", "records", str(worktree))

    code, said = _run(repo, capsys, worktree)

    assert code == 0
    assert str(worktree) in said
    assert _branches(worktree / LEDGER) == ["committed", "gone"]
    assert _git(repo, "status", "--porcelain") == ""


def test_a_checkout_of_another_repository_is_refused(
    repo: Path, ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    append_ledger(ledger, _line("gone"))
    other = tmp_path / "other"
    other.mkdir()
    _git(other, "init", "-q")

    code, said = _run(repo, capsys, other)

    assert code == 1
    assert "not a checkout of" in said
    assert not (other / LEDGER).exists()


def test_a_damaged_side_file_is_an_error_and_nothing_is_written(
    repo: Path, ledger: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    append_ledger(ledger, _line("gone"))
    side = ledger_side_file(ledger)
    assert side is not None
    side.write_text("not json\n")
    held = ledger.read_bytes()

    code, said = _run(repo, capsys)

    assert code == 2
    assert "not JSON" in said
    assert ledger.read_bytes() == held


def test_an_untracked_ledger_has_nothing_to_fold(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repo / ".claude" / "hooks-daemon").mkdir(parents=True)
    append_ledger(repo / LEDGER, _line("gone"))
    code, said = _run(repo, capsys)
    assert code == 0
    assert "nothing" in said


def test_the_command_line_names_the_verb() -> None:
    args = build_parser().parse_args(["branch-reject", "fold", "--into", "x"])
    assert args.func is cmd_branch_reject_fold
    assert args.into == Path("x")
