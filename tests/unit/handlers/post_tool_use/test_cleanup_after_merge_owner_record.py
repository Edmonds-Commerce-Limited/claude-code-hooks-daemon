"""The post-merge handler records what it merged for the seat's own later cleanup (Plan 00665 A1).

The hook path stays network-free: it reads refs and writes one small file, nothing else.
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.owner_merge_record import read_owned
from claude_code_hooks_daemon.daemon.install_layout import get_untracked_dir
from claude_code_hooks_daemon.handlers.post_tool_use.cleanup_after_merge import (
    CleanupAfterMergeHandler,
)


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-q", "-b", "main")
    _git(path, "config", "user.email", "t@example.com")
    _git(path, "config", "user.name", "t")
    _git(path, "commit", "-q", "--allow-empty", "-m", "root")
    return path


def _merge(repo: Path, name: str) -> str:
    _git(repo, "checkout", "-q", "-b", name)
    (repo / f"{name}.txt").write_text(name, encoding="utf-8")
    _git(repo, "add", f"{name}.txt")
    _git(repo, "commit", "-q", "-m", name)
    tip = _git(repo, "rev-parse", name)
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "-q", "--no-ff", "-m", f"Merge {name}", name)
    return tip


def _handler(mode: str = "act") -> CleanupAfterMergeHandler:
    handler = CleanupAfterMergeHandler()
    handler._branches = BranchesConfig.model_validate(
        {"default": "main", "cleanup_after_merge": {"mode": mode}}
    )
    return handler


def _input(repo: Path, command: str, session: str | None = "sess-1") -> dict[str, Any]:
    data: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(repo),
    }
    if session is not None:
        data["session_id"] = session
    return data


def _owned(repo: Path, session: str = "sess-1") -> dict[str, Any]:
    found = read_owned(get_untracked_dir(repo), session, now=time.time())
    return {m.name: m for m in found}


def test_a_merge_records_the_name_target_tip_and_session(repo: Path) -> None:
    tip = _merge(repo, "feat")
    _handler().handle(_input(repo, "git merge --no-ff feat"))
    entry = _owned(repo)["feat"]
    assert (entry.target, entry.tip, entry.session_id) == ("main", tip, "sess-1")
    assert abs(entry.recorded_at - time.time()) < 60


def test_the_record_survives_the_local_branch_being_deleted(repo: Path) -> None:
    _merge(repo, "feat")
    _handler("act").handle(_input(repo, "git merge feat"))
    assert _git(repo, "branch", "--list", "feat") == ""
    assert "feat" in _owned(repo)


def test_another_session_does_not_see_the_entry(repo: Path) -> None:
    _merge(repo, "feat")
    _handler().handle(_input(repo, "git merge feat"))
    assert _owned(repo, "sess-2") == {}


def test_without_a_session_nothing_is_recorded(repo: Path) -> None:
    _merge(repo, "feat")
    _handler().handle(_input(repo, "git merge feat", session=None))
    assert not (get_untracked_dir(repo) / "branch-owner-merges").exists()


def test_advise_mode_records_nothing(repo: Path) -> None:
    _merge(repo, "feat")
    _handler("advise").handle(_input(repo, "git merge feat"))
    assert _owned(repo) == {}


def test_a_merge_into_a_work_branch_records_nothing(repo: Path) -> None:
    _merge(repo, "feat")
    _git(repo, "checkout", "-q", "-b", "other")
    _handler().handle(_input(repo, "git merge feat"))
    assert _owned(repo) == {}


def test_the_hook_path_runs_no_remote_command(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from claude_code_hooks_daemon.core import branch_handover

    def forbidden(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("a network lookup ran on the hook path")

    monkeypatch.setattr(branch_handover, "open_pr_branches", forbidden)
    monkeypatch.setattr(branch_handover, "_live_holders", forbidden)
    _merge(repo, "feat")
    _handler().handle(_input(repo, "git merge feat"))
    assert "feat" in _owned(repo)
