"""Tests for the ``active-wip`` command (list, add, clear)."""

from __future__ import annotations

import argparse
import io
import subprocess
from pathlib import Path

import pytest
from tests.support.git_fixtures import git_setup_timeout

from claude_code_hooks_daemon.core.active_wip import (
    MAX_REASON_LENGTH,
    PUBLIC_NOTICE,
    active_wip_entries,
    add_active_wip,
)
from claude_code_hooks_daemon.daemon.active_wip_cli import (
    register_active_wip_command,
    run_active_wip,
)


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=git_setup_timeout(),
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    bare = tmp_path / "origin.git"
    subprocess.run(
        ["git", "init", "-q", "--bare", "-b", "main", str(bare)],
        check=True,
        timeout=git_setup_timeout(),
    )
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "Tess")
    _git(root, "remote", "add", "origin", str(bare))
    return root


def _run(
    repo: Path,
    action: str,
    branch: str | None = None,
    reason: str | None = None,
    seat: str = "seat-1",
) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = run_active_wip(
        action=action,
        repo=repo,
        remote="origin",
        branch=branch,
        reason=reason,
        seat=seat,
        stdout=out,
        stderr=err,
    )
    return code, out.getvalue(), err.getvalue()


class TestAdd:
    def test_adds_and_prints_the_public_notice(self, repo: Path) -> None:
        code, out, _ = _run(repo, "add", "feat/x", "migration under way")
        assert code == 0
        assert PUBLIC_NOTICE in out
        assert [e.branch for e in active_wip_entries(repo, remote="origin")] == ["feat/x"]

    def test_the_seat_is_recorded(self, repo: Path) -> None:
        _run(repo, "add", "feat/x", "r", seat="seat-9")
        assert active_wip_entries(repo, remote="origin")[0].seat == "seat-9"

    def test_a_reason_is_required(self, repo: Path) -> None:
        code, _, err = _run(repo, "add", "feat/x", None)
        assert code == 1
        assert "reason" in err

    def test_a_long_reason_is_refused(self, repo: Path) -> None:
        code, _, err = _run(repo, "add", "feat/x", "x" * (MAX_REASON_LENGTH + 1))
        assert code == 1
        assert str(MAX_REASON_LENGTH) in err
        assert active_wip_entries(repo, remote="origin") == []

    def test_a_failed_push_warns_with_the_retry_command(self, repo: Path, tmp_path: Path) -> None:
        _git(repo, "remote", "set-url", "origin", str(tmp_path / "gone.git"))
        code, out, _ = _run(repo, "add", "feat/x", "r")
        assert code == 0
        assert "WARNING" in out
        assert "Retry: git push" in out


class TestList:
    def test_empty(self, repo: Path) -> None:
        code, out, _ = _run(repo, "list")
        assert code == 0
        assert "No active wip" in out

    def test_lists_entries(self, repo: Path) -> None:
        add_active_wip(repo, "feat/x", "seat-1", "migration under way", remote="origin")
        code, out, _ = _run(repo, "list")
        assert code == 0
        assert "feat/x" in out
        assert "seat-1" in out
        assert "migration under way" in out

    def test_warns_when_the_ledger_is_possibly_stale(self, repo: Path, tmp_path: Path) -> None:
        add_active_wip(repo, "feat/x", "seat-1", "r", remote="origin")
        _git(repo, "remote", "set-url", "origin", str(tmp_path / "gone.git"))
        code, out, err = _run(repo, "list")
        assert code == 0
        assert "feat/x" in out
        assert "possibly stale" in err


class TestClear:
    def test_clears(self, repo: Path) -> None:
        add_active_wip(repo, "feat/x", "seat-1", "r", remote="origin")
        code, out, _ = _run(repo, "clear", "feat/x")
        assert code == 0
        assert "feat/x" in out
        assert active_wip_entries(repo, remote="origin") == []

    def test_unledgered_branch_exits_two(self, repo: Path) -> None:
        code, _, err = _run(repo, "clear", "ghost")
        assert code == 2
        assert "ghost" in err


class TestRegistration:
    def test_subcommands_parse(self) -> None:
        parser = argparse.ArgumentParser()
        sub = parser.add_subparsers()
        register_active_wip_command(sub)
        added = parser.parse_args(["active-wip", "add", "feat/x", "--reason", "why"])
        assert (added.active_wip_action, added.branch, added.reason) == ("add", "feat/x", "why")
        assert callable(added.func)
        assert parser.parse_args(["active-wip", "list"]).active_wip_action == "list"
        cleared = parser.parse_args(["active-wip", "clear", "feat/x"])
        assert (cleared.active_wip_action, cleared.branch) == ("clear", "feat/x")
