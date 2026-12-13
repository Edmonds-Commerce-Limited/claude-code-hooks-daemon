"""Tests for the Stop-event branch guard handler (Plan 00558 Task 4.4)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.constants import HandlerID, Priority
from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.branch_records import TOUCHED_KEY
from claude_code_hooks_daemon.handlers.stop.branch_stop_guard import BranchStopGuardHandler
from claude_code_hooks_daemon.handlers.utils import branch_stop_guard_base

SESSION = "sess-1"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    root = tmp_path / "repo"
    _git(tmp_path, "clone", "-q", str(remote), str(root))
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    (root / ".git" / "info" / "exclude").write_text("untracked/\n")
    _git(root, "checkout", "-q", "-b", "main")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    _git(root, "push", "-q", "-u", "origin", "main")
    _git(root, "remote", "set-head", "origin", "main")
    return root


@pytest.fixture
def handler(repo: Path, tmp_path: Path) -> BranchStopGuardHandler:
    instance = BranchStopGuardHandler()
    instance._project_root_override = repo
    instance._untracked_override = tmp_path / "untracked"
    instance._untracked_override.mkdir()
    return instance


def _leave_unpushed(repo: Path, name: str = "feat-a") -> None:
    _git(repo, "branch", name, "main")
    tree = _git(repo, "rev-parse", f"{name}^{{tree}}").strip()
    parent = _git(repo, "rev-parse", name).strip()
    tip = _git(repo, "commit-tree", tree, "-p", parent, "-m", "work").strip()
    _git(repo, "update-ref", f"refs/heads/{name}", tip)
    _git(repo, "config", "--add", f"branch.{name}.{TOUCHED_KEY}", f"{SESSION}:")


def _payload() -> dict[str, Any]:
    return {"hook_event_name": "Stop", "session_id": SESSION}


class TestStopHandler:
    def test_registration(self, handler: BranchStopGuardHandler) -> None:
        assert handler.handler_id == HandlerID.BRANCH_STOP_GUARD
        assert handler.priority == Priority.BRANCH_STOP_GUARD == 9
        assert handler.terminal is False

    def test_matches_a_real_stop(self, handler: BranchStopGuardHandler) -> None:
        assert handler.matches(_payload()) is True

    def test_does_not_match_without_session(self, handler: BranchStopGuardHandler) -> None:
        assert handler.matches({"hook_event_name": "Stop"}) is False

    def test_clean_repo_allows(self, handler: BranchStopGuardHandler) -> None:
        assert handler.handle(_payload()).decision == Decision.ALLOW

    def test_judges_the_project_root_whatever_directory_the_payload_names(
        self, handler: BranchStopGuardHandler, repo: Path, tmp_path: Path
    ) -> None:
        """Plan 00619 Task 2.1: the stop guard judges the session's own repository.

        The creation guard follows ``cd`` and ``-C`` into the clone a command runs in,
        because it judges that command. The stop guard judges the branches THIS
        session touched, recorded in the project's repository, so a payload whose
        ``cwd`` is another clone neither adds that clone's branches nor hides the
        project's own. The two differ by construction, and this pins the choice.
        """
        other = tmp_path / "other"
        _git(tmp_path, "clone", "-q", str(tmp_path / "remote.git"), str(other))
        _git(other, "config", "user.email", "t@example.com")
        _git(other, "config", "user.name", "t")
        _leave_unpushed(other, "elsewhere")
        assert handler.handle({**_payload(), "cwd": str(other)}).decision == Decision.ALLOW
        _leave_unpushed(repo)
        result = handler.handle({**_payload(), "cwd": str(other)})
        assert result.decision == Decision.DENY
        assert "feat-a" in (result.reason or "")
        assert "elsewhere" not in (result.reason or "")

    def test_unpushed_branch_denies_under_rule(
        self, handler: BranchStopGuardHandler, repo: Path
    ) -> None:
        _leave_unpushed(repo)
        result = handler.handle(_payload())
        assert result.decision == Decision.DENY
        assert "R-BRANCH-STOP-GUARD" in (result.reason or "")
        assert "feat-a" in (result.reason or "")

    def test_usage_pause_allows(
        self,
        handler: BranchStopGuardHandler,
        repo: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _leave_unpushed(repo)
        monkeypatch.setattr(branch_stop_guard_base, "hook_is_usage_paused", lambda _payload: True)
        assert handler.handle(_payload()).decision == Decision.ALLOW

    def test_allow_carries_context(self, handler: BranchStopGuardHandler, repo: Path) -> None:
        _leave_unpushed(repo)
        handler._branches = handler._branches.model_validate({"stop_guard": {"mode": "warn"}})
        result = handler.handle(_payload())
        assert result.decision == Decision.ALLOW
        assert any("feat-a" in line for line in result.context)

    def test_unexpected_failure_allows(
        self, handler: BranchStopGuardHandler, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def boom(*_args: object, **_kwargs: object) -> None:
            raise RuntimeError("boom")

        monkeypatch.setattr(branch_stop_guard_base, "decide_stop", boom)
        result = handler.handle(_payload())
        assert result.decision == Decision.ALLOW
        assert any("RuntimeError" in line and "boom" in line for line in result.context)

    def test_the_payloads_transcript_and_background_tasks_reach_the_gate(
        self, handler: BranchStopGuardHandler, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """N758: the live-agent reading needs both, and only the payload carries them."""
        seen: dict[str, object] = {}

        def capture(*_args: object, **kwargs: object) -> branch_stop_guard_base.StopDecision:
            seen.update(kwargs)
            return branch_stop_guard_base.StopDecision(None, ())

        monkeypatch.setattr(branch_stop_guard_base, "decide_stop", capture)
        tasks = [{"id": "a1", "type": "subagent", "status": "running"}]
        payload = {**_payload(), "transcript_path": "/t/sess-1.jsonl", "background_tasks": tasks}
        assert handler.handle(payload).decision == Decision.ALLOW
        assert seen["transcript_path"] == "/t/sess-1.jsonl"
        assert seen["background_tasks"] == tasks

    def test_a_payload_without_them_passes_nothing_to_read(
        self, handler: BranchStopGuardHandler, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: dict[str, object] = {}

        def capture(*_args: object, **kwargs: object) -> branch_stop_guard_base.StopDecision:
            seen.update(kwargs)
            return branch_stop_guard_base.StopDecision(None, ())

        monkeypatch.setattr(branch_stop_guard_base, "decide_stop", capture)
        handler.handle(_payload())
        assert seen["transcript_path"] == ""
        assert seen["background_tasks"] is None

    def test_acceptance_tests_declared(self, handler: BranchStopGuardHandler) -> None:
        assert handler.get_acceptance_tests()
