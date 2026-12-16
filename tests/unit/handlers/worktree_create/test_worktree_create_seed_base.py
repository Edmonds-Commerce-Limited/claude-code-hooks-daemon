"""The worktree branch starts at the freshly fetched remote default, not local HEAD (#655).

Real temporary repositories with a bare ``origin``: a worktree branch cut from the main
checkout's local HEAD would carry its unpushed commits and local pull merges into the
next pull request.
"""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.unit.handlers.worktree_create.test_worktree_create_handler import _init_repo

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.handlers.worktree_create import worktree_create_handler as wch
from claude_code_hooks_daemon.handlers.worktree_create.worktree_create_handler import (
    WorktreeCreateHandler,
)
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.utils.load_scaling import scaled_timeout


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    )
    return done.stdout.strip()


def _commit(repo: Path, name: str) -> str:
    (repo / name).write_text(name, encoding="utf-8")
    _git(repo, "add", name)
    _git(repo, "commit", "-q", "-m", name)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def origin(tmp_path: Path) -> Path:
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    return bare


@pytest.fixture
def repo(tmp_path: Path, origin: Path) -> Path:
    """A checkout on main whose ``origin`` is the bare repository and holds the same commit."""
    root = tmp_path / "proj"
    root.mkdir()
    _init_repo(root)
    _git(root, "remote", "add", "origin", str(origin))
    _git(root, "push", "-q", "-u", "origin", "main")
    _git(root, "remote", "set-head", "origin", "main")
    return root


def _input(repo: Path) -> dict[str, Any]:
    return {"cwd": str(repo), "name": "seeded", "prompt_id": "p", "session_id": "s"}


def _branch_of(result: Any) -> str:
    return Path(result.worktree_path).name


def test_unpushed_local_commit_does_not_ride_into_the_new_branch(repo: Path) -> None:
    _commit(repo, "unpushed.txt")
    result = WorktreeCreateHandler().handle(_input(repo))
    branch = _branch_of(result)
    assert _git(repo, "log", "origin/main.." + branch) == ""
    assert result.worktree_path is not None
    assert not (Path(result.worktree_path) / "unpushed.txt").exists()
    assert not result.guidance


def test_origin_ahead_of_local_is_fetched_and_used(
    repo: Path, tmp_path: Path, origin: Path
) -> None:
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", str(origin), str(other)], check=True)
    _git(other, "config", "user.email", "t@t.t")
    _git(other, "config", "user.name", "t")
    tip = _commit(other, "upstream.txt")
    _git(other, "push", "-q", "origin", "main")
    result = WorktreeCreateHandler().handle(_input(repo))
    assert _git(repo, "rev-parse", _branch_of(result)) == tip


def test_origin_behind_local_still_uses_origin(repo: Path) -> None:
    base = _git(repo, "rev-parse", "origin/main")
    _commit(repo, "one.txt")
    _commit(repo, "two.txt")
    result = WorktreeCreateHandler().handle(_input(repo))
    assert _git(repo, "rev-parse", _branch_of(result)) == base


def test_new_branch_does_not_track_the_remote_default(repo: Path) -> None:
    result = WorktreeCreateHandler().handle(_input(repo))
    probe = subprocess.run(
        ["git", "-C", str(repo), "config", "--get", f"branch.{_branch_of(result)}.merge"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert probe.returncode != 0


def test_configured_default_branch_is_used_not_a_hardcoded_main(repo: Path) -> None:
    _git(repo, "push", "-q", "origin", "main:develop")
    _commit(repo, "local-only.txt")
    handler = WorktreeCreateHandler()
    handler._branches = BranchesConfig(default="develop")
    result = handler.handle(_input(repo))
    assert _git(repo, "log", "origin/develop.." + _branch_of(result)) == ""
    assert _git(repo, "rev-parse", _branch_of(result)) == _git(repo, "rev-parse", "origin/develop")


def test_configured_remote_is_used(repo: Path, tmp_path: Path) -> None:
    upstream = tmp_path / "upstream.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(upstream)], check=True)
    _git(repo, "remote", "add", "up", str(upstream))
    _git(repo, "push", "-q", "up", "main")
    _commit(repo, "local-only.txt")
    handler = WorktreeCreateHandler()
    handler._branches = BranchesConfig(default="main", remote="up")
    result = handler.handle(_input(repo))
    assert _git(repo, "log", "up/main.." + _branch_of(result)) == ""


def test_failed_fetch_seeds_from_the_last_fetched_tracking_ref_and_warns(
    repo: Path, caplog: pytest.LogCaptureFixture
) -> None:
    base = _git(repo, "rev-parse", "origin/main")
    _commit(repo, "unpushed.txt")
    _git(repo, "remote", "set-url", "origin", str(repo / "no-such-remote.git"))
    with caplog.at_level(logging.WARNING):
        result = WorktreeCreateHandler().handle(_input(repo))
    assert result.worktree_path is not None
    assert _git(repo, "rev-parse", _branch_of(result)) == base
    assert not (Path(result.worktree_path) / "unpushed.txt").exists()
    assert result.guidance is not None
    assert "last-fetched" in result.guidance
    assert "fetch" in result.guidance
    assert any("last-fetched" in record.getMessage() for record in caplog.records)


def test_failed_fetch_without_a_tracking_ref_falls_back_to_local_head_and_warns(
    repo: Path, caplog: pytest.LogCaptureFixture
) -> None:
    local = _commit(repo, "unpushed.txt")
    _git(repo, "update-ref", "-d", "refs/remotes/origin/main")
    _git(repo, "remote", "set-url", "origin", str(repo / "no-such-remote.git"))
    with caplog.at_level(logging.WARNING):
        result = WorktreeCreateHandler().handle(_input(repo))
    assert result.worktree_path is not None
    assert _git(repo, "rev-parse", _branch_of(result)) == local
    assert result.guidance is not None
    assert "local HEAD" in result.guidance
    assert "fetch" in result.guidance
    assert any("local HEAD" in record.getMessage() for record in caplog.records)


def test_seed_from_head_keeps_the_local_head_and_never_fetches(repo: Path) -> None:
    local = _commit(repo, "unpushed.txt")
    handler = WorktreeCreateHandler()
    handler._seed_from = "head"
    seen: list[tuple[str, ...]] = []
    real = run_git

    def spy(cwd: Path, *args: str, **kwargs: Any) -> Any:
        seen.append(args)
        return real(cwd, *args, **kwargs)

    with patch.object(wch, "run_git", spy):
        result = handler.handle(_input(repo))
    assert _git(repo, "rev-parse", _branch_of(result)) == local
    assert not any(args and args[0] == "fetch" for args in seen)
    assert not result.guidance


def test_seed_from_remote_is_the_default(repo: Path) -> None:
    assert WorktreeCreateHandler()._seed_from == "remote"


@pytest.mark.parametrize(
    ("options", "flagged"),
    [
        ({"seed_from": "remote"}, set()),
        ({"seed_from": "head"}, set()),
        ({"seed_from": "origin"}, {"seed_from"}),
        ({"seed_from": True}, {"seed_from"}),
        ({}, set()),
    ],
)
def test_seed_from_option_is_validated(options: dict[str, Any], flagged: set[str]) -> None:
    assert set(WorktreeCreateHandler.validate_options(options)) == flagged


def test_no_remote_falls_back_to_local_head_and_warns(tmp_path: Path) -> None:
    root = tmp_path / "solo"
    root.mkdir()
    _init_repo(root)
    local = _git(root, "rev-parse", "HEAD")
    result = WorktreeCreateHandler().handle(_input(root))
    assert _git(root, "rev-parse", _branch_of(result)) == local
    assert result.guidance is not None
    assert "local HEAD" in result.guidance
    assert "no remote" in result.guidance


def test_unresolvable_default_falls_back_and_warns(repo: Path) -> None:
    local = _commit(repo, "unpushed.txt")
    with patch.object(wch, "resolve_default_branch", return_value=None):
        result = WorktreeCreateHandler().handle(_input(repo))
    assert _git(repo, "rev-parse", _branch_of(result)) == local
    assert result.guidance is not None
    assert "default branch" in result.guidance


def _fetch_timeouts_at_load(repo: Path, load: float) -> list[float]:
    """The timeouts the seed fetch ran with when the host load average is ``load`` on one CPU."""
    seen: list[tuple[tuple[str, ...], float]] = []
    real_run_git = run_git
    real_scaled = scaled_timeout

    def spy(cwd: Path, *args: str, timeout: float = 0, **kwargs: Any) -> Any:
        seen.append((args, timeout))
        return real_run_git(cwd, *args, timeout=timeout, **kwargs)

    def fixed_load(base: float, ceiling: float) -> float:
        return real_scaled(base, ceiling, load_averages=(load, load, load), cpu_count=1)

    with patch.object(wch, "run_git", spy), patch.object(wch, "scaled_timeout", fixed_load):
        WorktreeCreateHandler().handle(_input(repo))
    return [timeout for args, timeout in seen if args and args[0] == "fetch"]


def test_fetch_timeout_on_an_idle_host_is_the_seed_fetch_base(repo: Path) -> None:
    fetches = _fetch_timeouts_at_load(repo, 0.0)
    assert fetches
    assert all(timeout == Timeout.GIT_WORKTREE_SEED_FETCH for timeout in fetches)


def test_fetch_timeout_under_heavy_load_is_capped_at_the_seed_deadline(repo: Path) -> None:
    fetches = _fetch_timeouts_at_load(repo, 1000.0)
    assert fetches
    assert all(timeout == Timeout.GIT_WORKTREE_SEED_BASE for timeout in fetches)
