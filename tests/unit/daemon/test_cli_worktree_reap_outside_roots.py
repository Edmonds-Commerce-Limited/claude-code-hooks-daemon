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
from claude_code_hooks_daemon.utils.cli_command import whole_plan_command, whole_reap_command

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

    def test_the_command_that_judges_it_is_named_with_its_full_path_807(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _reap_only(repo, "wt3")
        out = capsys.readouterr().out
        assert whole_reap_command(str(repo / "untracked" / "wt3")) in out

    def test_a_run_over_all_names_the_command_that_lists_the_skipped_ones_807(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        args = argparse.Namespace(
            project_root=str(repo), base_branch="main", reap=False, only=None, reap_branches=False
        )
        cmd_worktree_reap(
            args, age_fn=lambda _p: 999_999.0, process_cwds_fn=lambda: {1: Path("/elsewhere")}
        )
        lines = capsys.readouterr().out.splitlines()
        assert any(line.startswith("SKIPPED") and "wt3" in line for line in lines)
        assert any(whole_plan_command() in line for line in lines)
        assert lines[-1].startswith("judged ")

    def test_the_path_names_it_too(self, repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
        _reap_only(repo, str(repo / "untracked" / "wt3"))
        assert "No agent worktree named" not in capsys.readouterr().out

    def test_nothing_is_removed(self, repo: Path) -> None:
        _reap_only(repo, "wt3")
        assert (repo / "untracked" / "wt3").is_dir()

    def test_the_advice_prints_the_head_and_the_remote_check(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        sha = _git(repo / "untracked" / "wt3", "rev-parse", "HEAD").strip()
        _reap_only(repo, "wt3")
        out = capsys.readouterr().out
        assert sha in out
        assert f"git branch -r --contains {sha}" in out
        assert "detached" in out
        assert "lose" in out

    def test_a_relative_path_names_it(self, repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
        _reap_only(repo, "untracked/wt3")
        assert "No agent worktree named" not in capsys.readouterr().out

    def test_a_failing_worktree_list_falls_back_to_not_found(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        listings: list[int] = []

        def failing_list(
            root: Path, *git_args: str, **kwargs: object
        ) -> subprocess.CompletedProcess[str]:
            if git_args[:2] == ("worktree", "list") and "--porcelain" in git_args:
                listings.append(1)
                # Fail only the lookup made for the unmatched name (the later listings).
                if len(listings) > 1:
                    return subprocess.CompletedProcess(git_args, 1, "", "boom")
            return subprocess.run(
                ["git", "-C", str(root), *git_args], capture_output=True, text=True, check=False
            )

        args = argparse.Namespace(
            project_root=str(repo), base_branch="main", reap=True, only=["wt3"], reap_branches=False
        )
        cmd_worktree_reap(
            args,
            run_fn=failing_list,
            age_fn=lambda _p: 999_999.0,
            process_cwds_fn=lambda: {1: Path("/elsewhere")},
        )
        assert "No agent worktree named 'wt3'" in capsys.readouterr().out


class TestAnUnknownNameStillSaysSo:
    """A name matching no registered worktree keeps the original wording."""

    def test_a_name_matching_nothing_is_not_found(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        exit_code = _reap_only(repo, "wt-nope")
        assert "No agent worktree named 'wt-nope'" in capsys.readouterr().out
        assert exit_code == 1
