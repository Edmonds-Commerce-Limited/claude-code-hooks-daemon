"""Tests for PlanWorkflowAssetCheckerHandler (Plan 00185 Task 3.2)."""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.handlers.session_start.plan_workflow_asset_checker import (
    PlanWorkflowAssetCheckerHandler,
    _mismatch_context,
    _unmounted_context,
)
from claude_code_hooks_daemon.install.plan_workflow import DEDUPE_AGENT_NAME


def _session_start_input(transcript_path: str | None = None) -> dict[str, Any]:
    hook_input: dict[str, Any] = {"hook_event_name": "SessionStart"}
    if transcript_path is not None:
        hook_input["transcript_path"] = transcript_path
    return hook_input


def _make_handler(plan_dir_rel: str | None = "CLAUDE/Plan") -> PlanWorkflowAssetCheckerHandler:
    handler = PlanWorkflowAssetCheckerHandler()
    # The registry injects this for planning-tagged handlers (None when the
    # plan workflow is disabled in config).
    handler._track_plans_in_project = plan_dir_rel
    return handler


class TestInit:
    def test_name_and_priority(self) -> None:
        handler = PlanWorkflowAssetCheckerHandler()
        assert handler.name == "plan-workflow-asset-checker"
        assert handler.priority == 59
        assert handler.terminal is False


class TestMatches:
    def test_disabled_workflow_does_not_match(self) -> None:
        handler = _make_handler(plan_dir_rel=None)
        assert handler.matches(_session_start_input()) is False

    def test_enabled_new_session_matches(self) -> None:
        handler = _make_handler()
        assert handler.matches(_session_start_input()) is True

    def test_resume_session_does_not_match(self, tmp_path: Path) -> None:
        transcript = tmp_path / "t.jsonl"
        transcript.write_text("x" * 200)
        handler = _make_handler()
        assert handler.matches(_session_start_input(str(transcript))) is False


class TestHandle:
    def test_silent_when_mkplan_present(self, tmp_path: Path) -> None:
        plan_dir = tmp_path / "CLAUDE" / "Plan"
        plan_dir.mkdir(parents=True)
        (plan_dir / "mkplan.bash").write_text("#!/bin/bash\n")
        handler = _make_handler()
        with patch(
            "claude_code_hooks_daemon.handlers.session_start."
            "plan_workflow_asset_checker.ProjectContext.project_root",
            return_value=tmp_path,
        ):
            result = handler.handle(_session_start_input())
        assert result.decision.value == "allow"
        assert result.context == []

    @staticmethod
    def _hybrid_project(root: Path) -> None:
        subprocess.run(
            ["git", "init", "--quiet", str(root)], check=True, timeout=Timeout.GIT_WORKTREE
        )
        (root / ".claude").mkdir()
        (root / ".claude" / "hooks-daemon.yaml").write_text(
            'version: "2.0"\nplan_workflow:\n  enabled: true\n  storage: hybrid\n'
        )
        plan_dir = root / "CLAUDE" / "Plan"
        plan_dir.mkdir(parents=True)
        (plan_dir / "mkplan.bash").write_text("#!/bin/bash\n")

    def _context(self, root: Path) -> list[str]:
        with patch(
            "claude_code_hooks_daemon.handlers.session_start."
            "plan_workflow_asset_checker.ProjectContext.project_root",
            return_value=root,
        ):
            return _make_handler().handle(_session_start_input()).context

    def test_advises_plans_mount_when_hybrid_and_never_mounted(self, tmp_path: Path) -> None:
        self._hybrid_project(tmp_path)
        text = "\n".join(self._context(tmp_path))
        assert "plans mount" in text
        assert "untracked/plan-meta" in text

    def test_advises_when_the_directory_is_there_but_is_not_the_plans_worktree(
        self, tmp_path: Path
    ) -> None:
        self._hybrid_project(tmp_path)
        (tmp_path / "untracked" / "plan-meta").mkdir(parents=True)
        assert "plans mount" in "\n".join(self._context(tmp_path))

    def test_silent_when_hybrid_and_mounted(self, tmp_path: Path) -> None:
        self._hybrid_project(tmp_path)
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@test.invalid", "-C", str(tmp_path)]
        subprocess.run(
            [*git, "commit", "--quiet", "--allow-empty", "-m", "x"],
            check=True,
            timeout=Timeout.GIT_WORKTREE,
        )
        subprocess.run([*git, "branch", "plans"], check=True, timeout=Timeout.GIT_WORKTREE)
        subprocess.run(
            [
                *git,
                "worktree",
                "add",
                "--quiet",
                str(tmp_path / "untracked" / "plan-meta"),
                "plans",
            ],
            check=True,
            timeout=Timeout.GIT_WORKTREE,
        )
        assert self._context(tmp_path) == []

    def test_silent_when_storage_is_tree(self, tmp_path: Path) -> None:
        self._hybrid_project(tmp_path)
        (tmp_path / ".claude" / "hooks-daemon.yaml").write_text(
            'version: "2.0"\nplan_workflow:\n  enabled: true\n'
        )
        assert self._context(tmp_path) == []

    def test_advises_when_mkplan_missing(self, tmp_path: Path) -> None:
        (tmp_path / "CLAUDE" / "Plan").mkdir(parents=True)  # dir exists, mkplan absent
        handler = _make_handler()
        with patch(
            "claude_code_hooks_daemon.handlers.session_start."
            "plan_workflow_asset_checker.ProjectContext.project_root",
            return_value=tmp_path,
        ):
            result = handler.handle(_session_start_input())
        assert result.decision.value == "allow"
        text = "\n".join(result.context)
        assert "mkplan.bash" in text
        assert "deploy-plan-workflow" in text

    def test_names_missing_journal_assets_too(self, tmp_path: Path) -> None:
        (tmp_path / "CLAUDE" / "Plan").mkdir(parents=True)
        handler = _make_handler()
        with patch(
            "claude_code_hooks_daemon.handlers.session_start."
            "plan_workflow_asset_checker.ProjectContext.project_root",
            return_value=tmp_path,
        ):
            result = handler.handle(_session_start_input())
        text = "\n".join(result.context)
        assert "_JOURNAL_TEMPLATE_.md" in text
        assert "PlanJournalling.md" in text

    def test_names_missing_dedupe_agent_too(self, tmp_path: Path) -> None:
        """Plan 00216: the dedupe scout is advertised by mkplan.bash and by
        plan_number_helper guidance, so an absent one points agents at an
        agent that does not exist — the same silent-breakage shape the rest of
        this handler exists to catch."""
        (tmp_path / "CLAUDE" / "Plan").mkdir(parents=True)
        handler = _make_handler()
        with patch(
            "claude_code_hooks_daemon.handlers.session_start."
            "plan_workflow_asset_checker.ProjectContext.project_root",
            return_value=tmp_path,
        ):
            result = handler.handle(_session_start_input())
        assert DEDUPE_AGENT_NAME in "\n".join(result.context)

    def test_reports_the_namespaced_name_not_a_bare_one(self, tmp_path: Path) -> None:
        """The advisory names a file the reader is about to look for, so it must
        name the DEPLOYED one. `.claude/agents/` is flat and client-owned: an
        advisory pointing at a bare `plan-dedupe-scout` sends them to a path
        that does not exist, or worse, to one of their own agents."""
        (tmp_path / "CLAUDE" / "Plan").mkdir(parents=True)
        handler = _make_handler()
        with patch(
            "claude_code_hooks_daemon.handlers.session_start."
            "plan_workflow_asset_checker.ProjectContext.project_root",
            return_value=tmp_path,
        ):
            result = handler.handle(_session_start_input())
        context = "\n".join(result.context)
        assert DEDUPE_AGENT_NAME.startswith("hooks-daemon-")
        assert "plan-dedupe-scout" not in context.replace(DEDUPE_AGENT_NAME, "")

    def test_present_dedupe_agent_is_not_reported_missing(self, tmp_path: Path) -> None:
        (tmp_path / "CLAUDE" / "Plan").mkdir(parents=True)
        agents_dir = tmp_path / ".claude" / "agents"
        agents_dir.mkdir(parents=True)
        (agents_dir / f"{DEDUPE_AGENT_NAME}.md").write_text("x")
        handler = _make_handler()
        with patch(
            "claude_code_hooks_daemon.handlers.session_start."
            "plan_workflow_asset_checker.ProjectContext.project_root",
            return_value=tmp_path,
        ):
            result = handler.handle(_session_start_input())
        assert DEDUPE_AGENT_NAME not in "\n".join(result.context)

    def test_silent_when_all_assets_present(self, tmp_path: Path) -> None:
        plan_dir = tmp_path / "CLAUDE" / "Plan"
        plan_dir.mkdir(parents=True)
        (plan_dir / "mkplan.bash").write_text("x")
        (plan_dir / "_JOURNAL_TEMPLATE_.md").write_text("x")
        (tmp_path / "CLAUDE" / "PlanJournalling.md").write_text("x")
        handler = _make_handler()
        with patch(
            "claude_code_hooks_daemon.handlers.session_start."
            "plan_workflow_asset_checker.ProjectContext.project_root",
            return_value=tmp_path,
        ):
            result = handler.handle(_session_start_input())
        assert result.context == []


class TestClaudeMd:
    def test_get_claude_md_present(self) -> None:
        handler = PlanWorkflowAssetCheckerHandler()
        guidance = handler.get_claude_md()
        assert guidance is not None
        assert "deploy-plan-workflow" in guidance


class TestAcceptance:
    def test_returns_list(self) -> None:
        handler = PlanWorkflowAssetCheckerHandler()
        assert isinstance(handler.get_acceptance_tests(), list)


class TestStorageMismatch:
    """A linked worktree says hybrid but the main checkout says tree: storage follows main."""

    def _setup(self, tmp_path: Path, main_storage: str, linked_storage: str) -> tuple[Path, Path]:
        main = tmp_path / "main"
        main.mkdir()
        subprocess.run(
            ["git", "init", "--quiet", str(main)], check=True, timeout=Timeout.GIT_WORKTREE
        )
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@test.invalid", "-C", str(main)]
        (main / ".claude").mkdir()
        (main / "CLAUDE" / "Plan").mkdir(parents=True)
        (main / "CLAUDE" / "Plan" / "mkplan.bash").write_text("#!/bin/bash\n")
        config = main / ".claude" / "hooks-daemon.yaml"
        template = 'version: "2.0"\nplan_workflow:\n  enabled: true\n  storage: {}\n'
        config.write_text(template.format(main_storage))
        subprocess.run([*git, "add", "-A"], check=True, timeout=Timeout.GIT_WORKTREE)
        subprocess.run(
            [*git, "commit", "--quiet", "-m", "x"], check=True, timeout=Timeout.GIT_WORKTREE
        )
        linked = tmp_path / "linked"
        subprocess.run(
            [*git, "worktree", "add", "--quiet", "-b", "b", str(linked)],
            check=True,
            timeout=Timeout.GIT_WORKTREE,
        )
        (linked / ".claude" / "hooks-daemon.yaml").write_text(template.format(linked_storage))
        return main, linked

    @staticmethod
    def _context(root: Path) -> str:
        with patch(
            "claude_code_hooks_daemon.handlers.session_start."
            "plan_workflow_asset_checker.ProjectContext.project_root",
            return_value=root,
        ):
            return "\n".join(_make_handler().handle(_session_start_input()).context)

    def test_advises_pulling_main_when_the_worktree_says_hybrid_and_main_says_tree(
        self, tmp_path: Path
    ) -> None:
        main, linked = self._setup(tmp_path, "tree", "hybrid")
        text = self._context(linked)
        assert str(main) in text
        assert "tree" in text
        assert "pull" in text

    def test_silent_when_both_agree(self, tmp_path: Path) -> None:
        _, linked = self._setup(tmp_path, "tree", "tree")
        assert self._context(linked) == ""

    def test_silent_when_main_is_hybrid_and_the_worktree_is_older(self, tmp_path: Path) -> None:
        main, linked = self._setup(tmp_path, "hybrid", "tree")
        (main / "untracked").mkdir()
        assert "pull" not in self._context(linked)


class TestUnreadableConfigIsLogged:
    """An unreadable plan_workflow config says nothing to the user but is logged."""

    _MODULE = "claude_code_hooks_daemon.handlers.session_start.plan_workflow_asset_checker"

    def test_unmounted_context_logs_when_the_spec_is_unreadable(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        with (
            caplog.at_level(logging.DEBUG, logger=self._MODULE),
            patch(f"{self._MODULE}.meta_spec_for_checkout", side_effect=ValueError("bad yaml")),
        ):
            assert _unmounted_context(tmp_path) == []
        assert "bad yaml" in caplog.text

    def test_mismatch_context_logs_when_the_config_is_unreadable(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        with (
            caplog.at_level(logging.DEBUG, logger=self._MODULE),
            patch(f"{self._MODULE}.main_checkout_of", side_effect=ValueError("bad config")),
        ):
            assert _mismatch_context(tmp_path) == []
        assert "bad config" in caplog.text
