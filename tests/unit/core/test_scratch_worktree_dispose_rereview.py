"""Re-review findings on the worktree scratch disposal (GitHub #874, #596).

A bare ``credentials`` folder is ordinary source and is judged like any entry; the landed-object
release keeps the store when ``git fsck`` fails or times out; the project's own protected paths
are honoured; and the refusal for a process in the worktree names it.
"""

from __future__ import annotations

import subprocess
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core.scratch_liveness import ProcessCwdReading
from claude_code_hooks_daemon.core.scratch_session import ensure_session_dir
from claude_code_hooks_daemon.core.scratch_worktree_dispose import (
    DisposeResult,
    _worktree_in_use,
    dispose_worktree_scratch,
)
from claude_code_hooks_daemon.utils.git_repo import GIT_TIMED_OUT, GitResult, run_git
from tests.support.scratch_tree import GitProject, build_git_project, git

_SESSION_ID = "aaaaaaaa11112222"
_ELSEWHERE: Mapping[int, Path] = {1: Path("/elsewhere")}


@pytest.fixture
def gp(tmp_path: Path) -> GitProject:
    gp = build_git_project(tmp_path)
    (gp.project / ".claude" / "hooks-daemon").mkdir(parents=True)
    return gp


@pytest.fixture
def worktree(gp: GitProject) -> Path:
    path = gp.tree.base / "wt-done"
    git(gp.project, "worktree", "add", "-q", "-b", "topic", str(path))
    return path


def _session(worktree: Path) -> Path:
    return ensure_session_dir(
        worktree / "untracked" / "scratch",
        _SESSION_ID,
        now=datetime(2026, 12, 1, tzinfo=UTC),
        checkout=str(worktree),
        branch="topic",
    ).path


def _dispose(
    gp: GitProject,
    worktree: Path,
    *,
    cwds: Mapping[int, Path] = _ELSEWHERE,
    git_runner: Any = None,
    proc_root: Path | None = None,
) -> DisposeResult:
    return dispose_worktree_scratch(
        gp.project,
        worktree,
        process_cwds=lambda: cwds,
        git_runner=git_runner,
        proc_root=proc_root,
    )


def _text(result: DisposeResult) -> str:
    return "\n".join(f"{line.entry}: {line.text}" for line in result.lines)


class TestACredentialsFolderIsOrdinarySource:
    def test_an_entry_holding_only_a_credentials_package_is_kept(
        self, gp: GitProject, worktree: Path
    ) -> None:
        draft = _session(worktree) / "draft"
        (draft / "credentials").mkdir(parents=True)
        (draft / "credentials" / "loader.py").write_text("unique code\n")
        result = _dispose(gp, worktree)
        assert (draft / "credentials" / "loader.py").exists()
        assert result.refused
        assert "unread" not in _text(result)

    def test_a_top_level_credentials_entry_of_notes_is_kept(
        self, gp: GitProject, worktree: Path
    ) -> None:
        entry = _session(worktree) / "credentials"
        entry.mkdir()
        (entry / "rotation-plan.md").write_text("two days of unique notes\n")
        result = _dispose(gp, worktree)
        assert (entry / "rotation-plan.md").exists()
        assert result.refused
        assert "credentials-looking" not in _text(result)


def _clean_clone(gp: GitProject, worktree: Path) -> Path:
    clone = _session(worktree) / "clone"
    git(gp.project, "clone", "-q", "--no-local", str(gp.project), str(clone))
    return clone


class _FsckRunner:
    """``run_git`` with ``fsck`` answered by ``outcome`` (or really run when None)."""

    def __init__(self, outcome: GitResult | None) -> None:
        self.outcome = outcome
        self.fscks: list[tuple[tuple[str, ...], Mapping[str, Any]]] = []

    def __call__(self, cwd: Path, *args: str, **kwargs: Any) -> GitResult:
        if "fsck" in args:
            self.fscks.append((args, kwargs))
            if self.outcome is not None:
                return self.outcome
        return run_git(cwd, *args, **kwargs)


class TestFsckIsBoundedAndFailsSafe:
    def test_a_clean_clone_is_released_by_a_bounded_connectivity_only_fsck(
        self, gp: GitProject, worktree: Path
    ) -> None:
        clone = _clean_clone(gp, worktree)
        runner = _FsckRunner(None)
        _dispose(gp, worktree, git_runner=runner)
        assert not clone.exists()
        assert runner.fscks
        for args, kwargs in runner.fscks:
            assert "--connectivity-only" in args
            assert kwargs["timeout"] == Timeout.GIT_FSCK_CONNECTIVITY

    def test_a_failed_fsck_keeps_the_store(self, gp: GitProject, worktree: Path) -> None:
        clone = _clean_clone(gp, worktree)
        failed = subprocess.CompletedProcess(["git", "fsck"], 1, "", "broken")
        result = _dispose(gp, worktree, git_runner=_FsckRunner(failed))
        assert clone.exists()
        assert result.refused

    def test_a_timed_out_fsck_keeps_the_store(self, gp: GitProject, worktree: Path) -> None:
        clone = _clean_clone(gp, worktree)
        timed_out = subprocess.CompletedProcess(["git", "fsck"], GIT_TIMED_OUT, "", "timed out")
        result = _dispose(gp, worktree, git_runner=_FsckRunner(timed_out))
        assert clone.exists()
        assert result.refused


def _project_patterns(gp: GitProject, *patterns: str, mode: str = "") -> None:
    lines = [
        "handlers:",
        "  pre_tool_use:",
        "    secret_file_guard:",
        "      enabled: true",
        "      options:",
        *([f"        mode: {mode}"] if mode else []),
        "        protected_paths:",
        *(f'          - "{each}"' for each in patterns),
    ]
    (gp.project / ".claude" / "hooks-daemon.yaml").write_text("\n".join(lines) + "\n")


class TestTheProjectsOwnProtectedPathsKeepWithoutReading:
    """A path only the project's own patterns protect is hidden from the sweep, and kept.

    The project's list says what must not be read; it does not say what a credentials store
    looks like, so it never licenses a deletion unread. Only the shipped patterns and the
    clear store folders do.
    """

    def test_a_configured_pattern_hides_a_file_and_keeps_its_entry(
        self, gp: GitProject, worktree: Path
    ) -> None:
        _project_patterns(gp, "*.zzprivate")
        run = _session(worktree) / "run"
        run.mkdir()
        (run / "data.zzprivate").write_text("value\n")
        (run / "server.log").write_text("noise\n")
        result = _dispose(gp, worktree)
        assert (run / "data.zzprivate").exists()
        assert result.refused
        assert "unread" not in _text(result)

    def test_a_project_protected_folder_that_cannot_be_hidden_is_still_kept(
        self, gp: GitProject, worktree: Path
    ) -> None:
        _project_patterns(gp, "clone")
        clone = _clean_clone(gp, worktree)
        result = _dispose(gp, worktree)
        assert clone.exists()
        assert "project's secret patterns protect" in _text(result)

    @pytest.mark.parametrize(
        ("patterns", "mode"),
        [(("*.*",), ""), (("*.*",), "replace"), (("*.md",), "")],
    )
    def test_a_broad_project_pattern_deletes_nothing_unread(
        self, gp: GitProject, worktree: Path, patterns: tuple[str, ...], mode: str
    ) -> None:
        _project_patterns(gp, *patterns, mode=mode)
        session = _session(worktree)
        (session / "plan.md").write_text("unique plan\n")
        draft = session / "draft"
        draft.mkdir()
        (draft / "notes.md").write_text("unique notes\n")
        (draft / "main.py").write_text("unique code\n")
        result = _dispose(gp, worktree)
        assert (session / "plan.md").exists()
        assert (draft / "notes.md").exists()
        assert (draft / "main.py").exists()
        assert "unread" not in _text(result)


class TestTheRefusalNamesTheProcess:
    def test_the_pid_and_command_are_named_with_the_way_out(
        self, gp: GitProject, worktree: Path, tmp_path: Path
    ) -> None:
        _session(worktree)
        proc = tmp_path / "proc"
        (proc / "7").mkdir(parents=True)
        (proc / "7" / "comm").write_text("vim\n")
        result = _dispose(gp, worktree, cwds={7: worktree / "src"}, proc_root=proc)
        text = _text(result)
        assert result.refused
        assert "pid 7" in text
        assert "vim" in text
        assert "from outside the worktree" in text

    def test_an_unreadable_command_still_names_the_pid(self, tmp_path: Path) -> None:
        worktree = tmp_path / "wt"
        root = worktree / "untracked" / "scratch"
        reading = ProcessCwdReading({4: worktree}, ())
        found = _worktree_in_use(reading, worktree, root, tmp_path / "no-proc")
        assert "pid 4" in found

    def test_a_process_whose_directory_cannot_be_read_is_treated_as_possibly_in_use(
        self, tmp_path: Path
    ) -> None:
        worktree = tmp_path / "wt"
        root = worktree / "untracked" / "scratch"
        reading = ProcessCwdReading({}, (9,))
        found = _worktree_in_use(reading, worktree, root, tmp_path / "no-proc")
        assert "pid 9" in found
        assert "could not be inspected" in found
