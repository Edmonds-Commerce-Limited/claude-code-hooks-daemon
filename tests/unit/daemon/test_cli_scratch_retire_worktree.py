"""``scratch retire --worktree <path>``: dispose of a finished linked worktree's scratch (GitHub #596)."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

import pytest
from tests.support.scratch_tree import GitProject, build_git_project, git

from claude_code_hooks_daemon.core import scratch_liveness
from claude_code_hooks_daemon.core.scratch_liveness import ProcessCwdReading
from claude_code_hooks_daemon.daemon.cli import cmd_scratch_retire

_SECRET = "TOPSEKRIT-value-7f3a"


@pytest.fixture
def gp(tmp_path: Path) -> GitProject:
    gp = build_git_project(tmp_path)
    (gp.project / ".claude" / "hooks-daemon").mkdir(parents=True)
    return gp


@pytest.fixture
def worktree(gp: GitProject) -> Path:
    path = gp.tree.base / "wt-done"
    git(gp.project, "worktree", "add", "-q", "-b", "topic", str(path))
    run = path / "untracked" / "scratch" / "s-20261201T000000Z-aaaaaaaa" / "server-run"
    (run / ".aws").mkdir(parents=True)
    (run / ".aws" / "token.txt").write_text(_SECRET)
    return path


def _args(gp: GitProject, worktree: Path | None, entries: list[str], dry_run: bool = False) -> Any:
    return argparse.Namespace(
        project_root=gp.project,
        entries=entries,
        worktree=None if worktree is None else str(worktree),
        dry_run=dry_run,
    )


def test_the_verb_disposes_and_prints_only_top_level_names(
    gp: GitProject, worktree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cmd_scratch_retire(
        _args(gp, worktree, []), environ={}, process_cwds=lambda: {1: Path("/elsewhere")}
    )
    shown = capsys.readouterr()
    assert code == 0
    assert "server-run" in shown.out
    assert "token.txt" not in shown.out + shown.err
    assert _SECRET not in shown.out + shown.err
    assert not (worktree / "untracked" / "scratch" / "s-20261201T000000Z-aaaaaaaa").exists()


def test_a_dry_run_deletes_nothing(
    gp: GitProject, worktree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cmd_scratch_retire(
        _args(gp, worktree, [], dry_run=True),
        environ={},
        process_cwds=lambda: {1: Path("/elsewhere")},
    )
    assert code == 0
    assert "would" in capsys.readouterr().out
    assert (worktree / "untracked" / "scratch" / "s-20261201T000000Z-aaaaaaaa").exists()


def test_the_callers_own_session_directory_in_the_worktree_is_kept(
    gp: GitProject, worktree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cmd_scratch_retire(
        _args(gp, worktree, []),
        environ={"CLAUDE_CODE_SESSION_ID": "aaaaaaaa11112222"},
        process_cwds=lambda: {1: Path("/elsewhere")},
    )
    assert code == 1
    assert "calling session" in capsys.readouterr().out
    assert (worktree / "untracked" / "scratch" / "s-20261201T000000Z-aaaaaaaa").exists()


def test_entries_with_a_worktree_name_entries_of_that_worktree_and_a_missing_one_is_refused(
    gp: GitProject, worktree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Since #1091 names go with --worktree: they are entries of THAT worktree's scratch.
    code = cmd_scratch_retire(
        _args(gp, worktree, ["x.log"]),
        environ={},
        process_cwds=lambda: {1: Path("/elsewhere")},
    )
    assert code == 1
    assert "not found" in capsys.readouterr().err


def test_an_uninspectable_process_refuses_whatever_the_entries_named(
    gp: GitProject,
    worktree: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The refusal depends on the process table, so the table is injected, not the host's.
    monkeypatch.setattr(
        scratch_liveness,
        "read_process_cwds",
        lambda **_kwargs: ProcessCwdReading({}, (1898,)),
    )
    code = cmd_scratch_retire(_args(gp, worktree, ["x.log"]), environ={})
    shown = capsys.readouterr()
    assert code == 1
    assert "could not be inspected" in shown.out + shown.err


def test_neither_entries_nor_a_worktree_is_refused(
    gp: GitProject, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cmd_scratch_retire(_args(gp, None, []), environ={}) == 1
    assert "--worktree" in capsys.readouterr().err


def test_a_path_that_is_not_a_worktree_is_refused(
    gp: GitProject, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cmd_scratch_retire(_args(gp, gp.tree.base / "nowhere", []), environ={})
    assert code == 1
    assert "refused" in capsys.readouterr().err


def test_with_no_entries_and_no_worktree_the_verb_refuses(
    gp: GitProject, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cmd_scratch_retire(_args(gp, None, []), environ={})
    assert code == 1
    assert "refused" in capsys.readouterr().err
