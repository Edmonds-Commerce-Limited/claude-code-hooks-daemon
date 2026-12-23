"""Plan 00672 case 7 (GitHub #1073, second comment): a session directory named after the caller, in another worktree.

A finished linked worktree's ``untracked/scratch/`` holds a session directory with the
same name as the calling session's own (a sub-agent's work recorded under the dispatching
session's id). ``scratch retire --worktree <path>`` refuses it: "kept, session directory
is the calling session's own". That name belongs to the calling session only in the main
checkout; inside another linked worktree it is a copy the caller can neither use nor
retire, so the worktree is held until the session ends.

Expected: on the ``--worktree`` route a session directory in a worktree other than the
caller's own is judged by its contents like any other entry. Only the caller's live
directory in its own checkout keeps the "calling session's own" refusal.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

import pytest
from tests.support.scratch_tree import GitProject, build_git_project, git

from claude_code_hooks_daemon.core.scratch_liveness import ProcessCwdReading
from claude_code_hooks_daemon.daemon.cli import cmd_scratch_retire

_SESSION = "s-20261201T000000Z-aaaaaaaa"
_CALLER_ID = "aaaaaaaa11112222"
_OWN_TEXT = "calling session"
_OLD = 1_700_000_000.0
_ELSEWHERE = {1: Path("/elsewhere")}


@pytest.fixture
def gp(tmp_path: Path) -> GitProject:
    gp = build_git_project(tmp_path)
    (gp.project / ".claude" / "hooks-daemon").mkdir(parents=True)
    return gp


def _two_old_plain_files(session_dir: Path) -> None:
    session_dir.mkdir(parents=True)
    for name in ("run-1.log", "run-2.log"):
        path = session_dir / name
        path.write_text("plain\n")
        os.utime(path, (_OLD, _OLD))


@pytest.fixture
def worktree(gp: GitProject) -> Path:
    """A finished linked worktree whose scratch holds a directory named after the caller."""
    path = gp.tree.base / "wt-done"
    git(gp.project, "worktree", "add", "-q", "-b", "topic", str(path))
    _two_old_plain_files(path / "untracked" / "scratch" / _SESSION)
    return path


def _args(gp: GitProject, worktree: Path | None, entries: list[str]) -> Any:
    return argparse.Namespace(
        project_root=gp.project,
        entries=entries,
        worktree=None if worktree is None else str(worktree),
        dry_run=False,
    )


def _retire(
    gp: GitProject,
    worktree: Path | None,
    entries: list[str],
    capsys: pytest.CaptureFixture[str],
) -> tuple[int, str]:
    code = cmd_scratch_retire(
        _args(gp, worktree, entries),
        environ={"CLAUDE_CODE_SESSION_ID": _CALLER_ID},
        process_cwds=lambda: _ELSEWHERE,
    )
    shown = capsys.readouterr()
    return code, shown.out + shown.err


class TestASessionDirectoryNamedAfterTheCallerInAnotherWorktree:
    def test_it_is_not_refused_as_the_callers_own(
        self, gp: GitProject, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """RED now: kept, 'session directory is the calling session's own', exit 1."""
        _code, shown = _retire(gp, worktree, [], capsys)
        assert _OWN_TEXT not in shown, shown

    def test_it_is_judged_by_its_contents(
        self, gp: GitProject, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """RED now: the verdict is the name, never the two old plain files it holds."""
        code, shown = _retire(gp, worktree, [], capsys)
        assert _OWN_TEXT not in shown, shown
        for name in ("run-1.log", "run-2.log"):
            assert f"disposed {_SESSION}/{name} (deleted" in shown, shown
        assert code == 0, shown
        assert not (worktree / "untracked" / "scratch" / _SESSION / "run-1.log").exists()
        assert not (worktree / "untracked" / "scratch" / _SESSION / "run-2.log").exists()

    def test_a_named_entry_inside_it_is_retired(
        self, gp: GitProject, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """RED now: the callers-own hold keeps the directory whole; a named plain file may go."""
        code, shown = _retire(gp, worktree, [f"{_SESSION}/run-1.log"], capsys)
        assert _OWN_TEXT not in shown, shown
        assert code == 0, shown
        assert not (worktree / "untracked" / "scratch" / _SESSION / "run-1.log").exists()


class TestTheSafetiesTheFixMustKeep:
    """Inverse safety, PASS now.

    The main-checkout half of the issue's red ("the same directory in the main
    checkout's scratch is still refused") has no unit form: `scratch retire` without
    `--worktree` retires entries of the caller's own session directory and never
    refuses it as "the calling session's own". The existing
    `test_cli_scratch_retire_worktree.py::test_the_callers_own_session_directory_in_the_worktree_is_kept`
    pins the OPPOSITE of the case-7 expectation for a worktree path and must be revised
    by the fix, to the caller's own checkout.
    """

    def test_an_uninspectable_process_table_still_refuses_the_worktree_route(
        self,
        gp: GitProject,
        worktree: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Inverse safety, PASS now: whatever the entries, an unreadable table refuses."""
        from claude_code_hooks_daemon.core import scratch_liveness

        monkeypatch.setattr(
            scratch_liveness,
            "read_process_cwds",
            lambda **_kwargs: ProcessCwdReading({}, (1898,)),
        )
        code = cmd_scratch_retire(
            _args(gp, worktree, []), environ={"CLAUDE_CODE_SESSION_ID": _CALLER_ID}
        )
        assert code == 1
        assert "could not be inspected" in "".join(capsys.readouterr())
