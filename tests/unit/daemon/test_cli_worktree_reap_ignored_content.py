"""`worktree-reap` keeps a worktree whose removal would lose ignored content.

Plan 00627 Task 6.2, Unit 1. The reap predicate reads `git status --porcelain`,
which does not list ignored files, and `reap_worktree` runs a plain `git
worktree remove`, which deletes them. So a worktree holding an ignored scratch
note passed the predicate and lost the note. These tests use a real repository
and a real linked worktree, because the defect lives in what git does.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import time
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import branch_cleanup, merged_worktree_disposal
from claude_code_hooks_daemon.daemon.cli import cmd_worktree_reap
from claude_code_hooks_daemon.utils.git_repo import run_git

pytestmark = pytest.mark.usefixtures("default_branch_is_main")

_NAME = "agent-scratch-1"


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    )
    return result.stdout


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Test Author")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "test@example.com")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Test Author")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test@example.com")
    monkeypatch.setenv("HOME", str(tmp_path))
    # Plan 00665 O10: scratch is disposed of only past its TTL, so the clock moves forward.
    monkeypatch.setattr(merged_worktree_disposal, "_now", lambda: time.time() + 48 * 3600)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """``main`` and a linked ``agent-*`` worktree level with it, ``untracked/`` ignored."""
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-b", "main")
    (path / ".gitignore").write_text("untracked/\n.claude/worktrees/\n", encoding="utf-8")
    _git(path, "add", ".gitignore")
    _git(path, "commit", "-m", "Initial commit")
    worktree = path / ".claude" / "worktrees" / _NAME
    _git(path, "worktree", "add", "-b", _NAME, str(worktree))
    # Started and merged: a worktree that never committed is not given consent.
    (worktree / "work.txt").write_text("done\n", encoding="utf-8")
    _git(worktree, "add", "work.txt")
    _git(worktree, "commit", "-m", "Work")
    _git(path, "merge", "--ff-only", _NAME)
    # Disposal proves the merge against the remote default, so one holds main.
    bare = tmp_path / "origin.git"
    _git(tmp_path, "init", "--bare", "-b", "main", str(bare))
    _git(path, "remote", "add", "origin", str(bare))
    _git(path, "push", "--quiet", "origin", "main")
    _git(path, "fetch", "--quiet", "origin")
    return path


def _worktree(repo: Path) -> Path:
    return repo / ".claude" / "worktrees" / _NAME


def _reap(repo: Path, *, reap: bool) -> int:
    args = argparse.Namespace(
        project_root=str(repo), base_branch="main", reap=reap, only=None, reap_branches=False
    )
    return cmd_worktree_reap(
        args, age_fn=lambda _p: 999_999.0, process_cwds_fn=lambda: {1: Path("/elsewhere")}
    )


def _line_for(out: str) -> str:
    """The worktree's verdict line: the last naming it, after any evacuation detail."""
    return [line for line in out.splitlines() if _NAME in line][-1]


def test_the_fixture_worktree_is_otherwise_reapable(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Guards the fixture: with no ignored content the worktree IS reaped."""
    _reap(repo, reap=True)
    assert not _worktree(repo).exists()
    assert "REAPED" in capsys.readouterr().out


def test_a_merged_clean_worktree_is_reaped_on_a_machine_with_no_gh(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Git alone proves it: merged into the default branch, no commit only its own record holds."""
    real_git = shutil.which("git")
    assert real_git is not None
    bin_dir = tmp_path / "git-only-bin"
    bin_dir.mkdir()
    (bin_dir / "git").symlink_to(real_git)
    monkeypatch.setenv("PATH", str(bin_dir))
    assert shutil.which("gh") is None

    rc = _reap(repo, reap=True)

    out = capsys.readouterr().out
    assert rc == 0, out
    assert "REAPED" in out
    assert not _worktree(repo).exists()


def test_an_ignored_scratch_note_of_a_merged_worktree_is_deleted_with_it(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    note = _worktree(repo) / "untracked" / "scratch" / "notes.log"
    note.parent.mkdir(parents=True)
    note.write_text("work that exists nowhere else\n", encoding="utf-8")

    rc = _reap(repo, reap=True)

    out = capsys.readouterr().out
    assert rc == 0, out
    assert not note.exists()
    assert "DELETED" in out
    assert not _worktree(repo).exists()
    assert _NAME not in _git(repo, "branch", "--list", _NAME)


def test_the_dry_run_reports_keep_not_a_removal(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    note = _worktree(repo) / "untracked" / "scratch" / "notes.log"
    note.parent.mkdir(parents=True)
    note.write_text("x\n", encoding="utf-8")

    _reap(repo, reap=False)

    out = capsys.readouterr().out
    assert _line_for(out).startswith("KEEP")
    assert "would remove" not in out.lower()


def test_a_store_the_configured_regenerable_list_names_does_not_keep_the_worktree(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """#862: the reap judges a loss by the guard's rule, the configured regenerable globs."""
    store = _worktree(repo) / "untracked" / "qa" / "report.json"
    store.parent.mkdir(parents=True)
    store.write_text("{}\n", encoding="utf-8")

    _reap(repo, reap=True)

    assert not _worktree(repo).exists()
    assert "REAPED" in capsys.readouterr().out


def test_a_git_failure_reading_the_worktree_keeps_it(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unread tree is never called clean."""
    worktree = _worktree(repo)

    def failing_in_the_worktree(
        cwd: Path,
        *args: str,
        timeout: float = 30.0,
        env: Mapping[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        if Path(cwd) == worktree and args[0] == "ls-files":
            return subprocess.CompletedProcess([], 128, "", "fatal: injected")
        return run_git(cwd, *args, timeout=timeout, env=env)

    monkeypatch.setattr(branch_cleanup, "run_git", failing_in_the_worktree)

    _reap(repo, reap=True)

    assert worktree.exists()
    line = _line_for(capsys.readouterr().out)
    assert line.startswith("KEEP")
    assert "injected" in line


def test_a_note_written_after_the_blockers_check_is_not_deleted(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Plan 00627 finding 4: the blockers are read again just before the removal.

    The seam runs the real check, then writes an ignored note into the worktree
    after the first check returns, as an agent still at work would.
    """
    note = _worktree(repo) / "untracked" / "scratch" / "late.md"
    calls: list[Path] = []

    def check_then_write(path: Path, regenerable: Sequence[str]) -> tuple[str, ...]:
        found = branch_cleanup.worktree_blockers(path, regenerable)
        calls.append(path)
        if len(calls) == 1:
            note.parent.mkdir(parents=True)
            note.write_text("written after the check\n", encoding="utf-8")
        return found

    args = argparse.Namespace(
        project_root=str(repo), base_branch="main", reap=True, only=None, reap_branches=False
    )
    rc = cmd_worktree_reap(
        args,
        age_fn=lambda _p: 999_999.0,
        process_cwds_fn=lambda: {1: Path("/elsewhere")},
        blockers_fn=check_then_write,
    )

    assert note.read_text(encoding="utf-8") == "written after the check\n"
    line = _line_for(capsys.readouterr().out)
    assert line.startswith("KEEP")
    assert "untracked/" in line
    assert rc == 1
    assert _NAME in _git(repo, "branch", "--list", _NAME)


def _write(path: Path, text: str = "x\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_a_merged_worktree_holding_only_regenerable_content_is_reaped(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """#862: the reap's loss check is the guard's rule (the configured regenerable globs)."""
    worktree = _worktree(repo)
    (repo / ".gitignore").write_text(
        "untracked/\n.claude/worktrees/\n__pycache__/\n*.egg-info/\n", encoding="utf-8"
    )
    _write(repo / "src" / "pkg" / "mod.py")
    _git(repo, "add", ".gitignore", "src")
    _git(repo, "commit", "-m", "Ignore generated output")
    _git(worktree, "merge", "--ff-only", "main")
    _git(repo, "push", "--quiet", "origin", "main")
    _git(repo, "fetch", "--quiet", "origin")
    _write(worktree / "untracked" / ".python-cmd-cache" / "entry.json")
    _write(worktree / "src" / "pkg" / "__pycache__" / "mod.pyc")
    _write(worktree / "src" / "pkg.egg-info" / "PKG-INFO")

    rc = _reap(repo, reap=True)

    out = capsys.readouterr().out
    assert rc == 0, out
    assert "REAPED" in out, out
    assert not worktree.exists()


def test_a_merged_worktree_holding_a_non_regenerable_ignored_file_is_kept_naming_it(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    worktree = _worktree(repo)
    (repo / ".gitignore").write_text(
        "untracked/\n.claude/worktrees/\n__pycache__/\n*.keepsake\n", encoding="utf-8"
    )
    _write(repo / "src" / "pkg" / "mod.py")
    _git(repo, "add", ".gitignore", "src")
    _git(repo, "commit", "-m", "Ignore notes")
    _git(worktree, "merge", "--ff-only", "main")
    _git(repo, "push", "--quiet", "origin", "main")
    _git(repo, "fetch", "--quiet", "origin")
    _write(worktree / "src" / "pkg" / "__pycache__" / "mod.pyc")
    _write(worktree / "findings.keepsake", "only copy\n")

    _reap(repo, reap=True)

    assert worktree.exists()
    line = _line_for(capsys.readouterr().out)
    assert line.startswith("KEEP")
    assert "findings.keepsake" in line
