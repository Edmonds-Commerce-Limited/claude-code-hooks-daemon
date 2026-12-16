"""`worktree-reap --only` names a registered worktree that lies outside its roots (#619).

A worktree git has registered under `untracked/wt3` is outside the roots the
reaper covers (`untracked/worktrees/`, `.claude/worktrees/`). Saying "No agent
worktree named" about it is false: it exists. These tests use a real repository
and a real detached linked worktree, because the defect is in what git lists.
"""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.daemon.cli import cmd_worktree_reap

pytestmark = pytest.mark.usefixtures("default_branch_is_main")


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


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """``main`` plus a detached linked worktree at ``untracked/wt3``."""
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-b", "main")
    (path / ".gitignore").write_text("untracked/\n", encoding="utf-8")
    _git(path, "add", ".gitignore")
    _git(path, "commit", "-m", "Initial commit")
    _git(path, "worktree", "add", "--detach", str(path / "untracked" / "wt3"), "HEAD")
    return path


def _reap_only(repo: Path, name: str) -> int:
    args = argparse.Namespace(
        project_root=str(repo), base_branch="main", reap=True, only=[name], reap_branches=False
    )
    return cmd_worktree_reap(
        args, age_fn=lambda _p: 999_999.0, process_cwds_fn=lambda: {1: Path("/elsewhere")}
    )


class TestOnlyNamesARegisteredWorktreeOutsideTheRoots:
    """A worktree git knows but the reaper does not cover is named truthfully."""

    def test_the_basename_is_reported_as_existing_but_not_covered(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        exit_code = _reap_only(repo, "wt3")
        out = capsys.readouterr().out
        assert "No agent worktree named" not in out
        assert str(repo / "untracked" / "wt3") in out
        assert "untracked/worktrees/" in out
        assert ".claude/worktrees/" in out
        assert "not reaped" in out
        assert exit_code == 1

    def test_the_advice_is_a_plain_remove_never_forced(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _reap_only(repo, "wt3")
        out = capsys.readouterr().out
        assert f"git worktree remove {repo / 'untracked' / 'wt3'}" in out
        assert "remove --force" not in out
        assert "remove -f" not in out

    def test_the_path_names_it_too(self, repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
        _reap_only(repo, str(repo / "untracked" / "wt3"))
        assert "No agent worktree named" not in capsys.readouterr().out

    def test_nothing_is_removed(self, repo: Path) -> None:
        _reap_only(repo, "wt3")
        assert (repo / "untracked" / "wt3").is_dir()


class TestAnUnknownNameStillSaysSo:
    """A name matching no registered worktree keeps the original wording."""

    def test_a_name_matching_nothing_is_not_found(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        exit_code = _reap_only(repo, "wt-nope")
        assert "No agent worktree named 'wt-nope'" in capsys.readouterr().out
        assert exit_code == 1
