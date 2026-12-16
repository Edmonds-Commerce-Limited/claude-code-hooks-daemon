"""The park push outlives a slow pre-push hook and names its timeout when it fires (Plan 00665, D2)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core import branch_park
from claude_code_hooks_daemon.core.branch_park import park_branch
from claude_code_hooks_daemon.utils.git_repo import GIT_TIMED_OUT
from tests.conftest import HERMETIC_GIT_EMAIL
from tests.support.git_fixtures import git_setup_timeout

_IDLE = (0.0, 0.0, 0.0)
_LOAD_PATH = "claude_code_hooks_daemon.utils.load_scaling.os.getloadavg"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=git_setup_timeout(),
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A clone whose branch ``work`` is published to ``origin``."""
    subprocess.run(
        ["git", "init", "-q", "--bare", "-b", "main", str(tmp_path / "origin.git")],
        check=True,
        timeout=git_setup_timeout(),
    )
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", HERMETIC_GIT_EMAIL)
    _git(root, "config", "user.name", "Tess")
    _git(root, "remote", "add", "origin", str(tmp_path / "origin.git"))
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    _git(root, "push", "-q", "origin", "main")
    _git(root, "checkout", "-q", "-b", "work")
    (root / "w.txt").write_text("x")
    _git(root, "add", "w.txt")
    _git(root, "commit", "-q", "-m", "work")
    _git(root, "push", "-q", "origin", "work")
    _git(root, "checkout", "-q", "main")
    return root


def _timing_out(sink: dict[str, float]) -> Any:
    real = branch_park.run_git

    def fake(cwd: Path, *args: str, timeout: float = 0, **kw: Any) -> Any:
        if args and args[0] == "push":
            sink["push"] = timeout
            return subprocess.CompletedProcess(["git", *args], GIT_TIMED_OUT, "", "timed out")
        return real(cwd, *args, **({"timeout": timeout} if timeout else {}), **kw)

    return fake


class TestPushTimeout:
    def test_push_budget_covers_a_slow_pre_push_hook(self, repo: Path) -> None:
        seen: dict[str, float] = {}
        with (
            patch.object(branch_park, "run_git", _timing_out(seen)),
            patch(_LOAD_PATH, return_value=_IDLE),
        ):
            park_branch(repo, "work", reason="r", remote="origin")
        assert seen["push"] == Timeout.GIT_PUSH_HOOK
        assert Timeout.GIT_PUSH_HOOK > Timeout.GIT_FETCH_SESSION

    def test_a_push_that_times_out_names_the_timeout_and_the_retry(self, repo: Path) -> None:
        seen: dict[str, float] = {}
        with (
            patch.object(branch_park, "run_git", _timing_out(seen)),
            patch(_LOAD_PATH, return_value=_IDLE),
        ):
            result = park_branch(repo, "work", reason="r", remote="origin")
        assert result.pushed is False
        assert result.push_error is not None
        assert f"{Timeout.GIT_PUSH_HOOK:g}" in result.push_error
        assert "pre-push" in result.push_error
        assert result.retry_command == "git push origin work"
        assert "may not have been pushed" in result.push_error
        assert _git(repo, "rev-parse", "work") == result.sha
        assert "Parked-Reason: r" in _git(repo, "log", "-1", "--format=%B", "work")

    def test_a_remote_only_push_timeout_names_the_timeout_and_keeps_the_park(
        self, repo: Path
    ) -> None:
        _git(repo, "branch", "-D", "work")
        seen: dict[str, float] = {}
        with (
            patch.object(branch_park, "run_git", _timing_out(seen)),
            patch(_LOAD_PATH, return_value=_IDLE),
        ):
            result = park_branch(repo, "work", reason="r", remote="origin")
        assert seen["push"] == Timeout.GIT_PUSH_HOOK
        assert result.pushed is False
        assert result.push_error is not None
        assert f"{Timeout.GIT_PUSH_HOOK:g}" in result.push_error
        assert "pre-push" in result.push_error
        assert "may not have been pushed" in result.push_error
        assert _git(repo, "rev-parse", "refs/heads/work") == result.sha
        assert "Parked-Reason: r" in _git(repo, "log", "-1", "--format=%B", "work")
