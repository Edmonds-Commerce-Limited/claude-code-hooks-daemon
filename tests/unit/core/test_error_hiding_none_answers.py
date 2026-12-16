"""Fail-closed None answers that the error-hiding audit exempts by function name.

Each one is logged through log_and_continue with a reason, and its caller reads None as
"unknown, so refuse" (scripts/qa/error_hiding_exclusions.json names these tests).
"""

from __future__ import annotations

import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from claude_code_hooks_daemon.core import branch_stop_guard, merged_worktree_disposal, worktree_side
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.core.release_branch_exemption import authorised_release_reason
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler


def _unreadable(*_args: Any, **_kwargs: Any) -> bool:
    raise RuntimeError("creator record is unreadable")


class TestUnreadableCreatorRecord:
    def test_an_unreadable_record_names_no_missing_creator(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, tmp_path: Path
    ) -> None:
        monkeypatch.setattr(branch_stop_guard, "has_creator_record", _unreadable)
        record: Any = SimpleNamespace(name="topic")
        with caplog.at_level(logging.WARNING):
            assert branch_stop_guard._no_creator_finding(tmp_path, record) is None
        assert "creator record of topic is unreadable" in caplog.text

    def test_an_unreadable_record_files_nothing_for_removal(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, tmp_path: Path
    ) -> None:
        monkeypatch.setattr(branch_stop_guard, "creator_is_agent", _unreadable)
        record: Any = SimpleNamespace(name="topic", worktree=None)
        filing: Any = SimpleNamespace(session_id="s", agent_id="a")
        budget: Any = None
        with caplog.at_level(logging.WARNING):
            result = branch_stop_guard._filed_finding(
                tmp_path, record, filing, held=False, agent=None, budget=budget
            )
        assert result is None
        assert "the branch is not filed for removal" in caplog.text


class TestUnreadableProjectConfig:
    def test_an_unreadable_config_keeps_scratch(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        config = tmp_path / ".claude" / "hooks-daemon.yaml"
        config.parent.mkdir()
        config.write_text("daemon: [unclosed", encoding="utf-8")
        with caplog.at_level(logging.WARNING):
            assert merged_worktree_disposal.project_scratch_config(tmp_path) is None
        assert "scratch is kept" in caplog.text


class TestUnreadableReleaseState:
    def test_an_unreadable_state_file_is_logged_and_grants_nothing(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        state = tmp_path / "untracked" / "release-state.json"
        state.parent.mkdir()
        state.write_text("{not json", encoding="utf-8")
        with caplog.at_level(logging.WARNING):
            assert authorised_release_reason(tmp_path, "release/9.9.9", 1) is None
        assert "unreadable release state counts as present" in caplog.text


class _Budget:
    """Stands in for worktree_side._Budget: every share is one second."""

    def share(self, _calls: int, _step: str) -> float:
        return 1.0


class TestUnreadableAdminRecord:
    @staticmethod
    def _unheld(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path, failure: Exception
    ) -> tuple[Path, dict[Path, str], list[str]]:
        def failing(*_args: Any, **_kwargs: Any) -> tuple[str, ...]:
            raise failure

        monkeypatch.setattr(worktree_side, "_admin_dir", lambda _common, _record: tmp_path)
        monkeypatch.setattr(worktree_side, "_admin_commits", failing)
        gone = Path("/gone/worktree")
        item: Any = SimpleNamespace(
            side=worktree_side.WorktreeSide.TRULY_GONE, record=SimpleNamespace(path=gone)
        )
        listing: Any = SimpleNamespace(classified=(item,), common_git_dir=tmp_path)
        budget: Any = _Budget()
        problems: list[str] = []
        unheld = worktree_side._unheld_detached_heads(tmp_path, listing, budget, problems)
        return gone, unheld, problems

    @pytest.mark.parametrize("failure", [ValueError("git failed"), OSError("unreadable")])
    def test_a_record_git_cannot_answer_for_is_unheld_and_named(
        self,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
        tmp_path: Path,
        failure: Exception,
    ) -> None:
        with caplog.at_level(logging.WARNING):
            gone, unheld, problems = self._unheld(monkeypatch, tmp_path, failure)
        assert gone in unheld
        assert "could not be read" in unheld[gone]
        assert any(str(gone) in line for line in problems)
        assert "reported unheld and locked against the prune" in caplog.text


class TestPayloadCwd:
    def test_no_directory_and_no_project_reads_as_unknown(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def uninitialised() -> Path:
            raise RuntimeError("ProjectContext not initialized")

        monkeypatch.setattr(ProjectContext, "project_root", uninitialised)
        assert DestructiveGitHandler._payload_cwd({}) is None
