"""Tests for UsageSpawnCutoffHandler (Plan 00479 Task 7.1).

Near the account usage limit the main thread may not start new parallel work
(Agent/Task, Workflow, background Bash); everything else, and every sub-agent,
carries on.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.config.models import (
    Config,
    HostConfig,
    UsageCeilingConfig,
    UsageSpawnCutoffConfig,
)
from claude_code_hooks_daemon.constants import HandlerID, HandlerTag, Priority
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.handler_scope import HandlerScope
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.core.usage_snapshot import UsageSnapshot, UsageWindow
from claude_code_hooks_daemon.handlers.pre_tool_use.usage_spawn_cutoff import (
    UsageSpawnCutoffHandler,
)
from claude_code_hooks_daemon.utils.usage_environment import UsageEnvironment
from claude_code_hooks_daemon.utils.usage_pause import write_usage_override
from claude_code_hooks_daemon.utils.usage_pause_gate import EARLY_READING_MAX_AGE_SECONDS

NOW = 1_790_000_000.0
SESSION = "sess-1"


def _handler(
    five: float | None = 96.0,
    seven: float | None = None,
    *,
    config: Config | None = None,
    observed_at: float = NOW,
) -> UsageSpawnCutoffHandler:
    snapshot = UsageSnapshot(
        five_hour=None if five is None else UsageWindow(five, int(NOW + 3600), observed_at),
        seven_day=None if seven is None else UsageWindow(seven, int(NOW + 86400), observed_at),
    )
    loaded = config or Config()
    handler = UsageSpawnCutoffHandler()
    handler._env = UsageEnvironment(
        clock=lambda: NOW, config_loader=lambda: loaded, usage_loader=lambda _n: snapshot
    )
    return handler


def _hook(tool: str = "Agent", **tool_input: Any) -> dict[str, Any]:
    return {
        "tool_name": tool,
        "tool_input": tool_input,
        "session_id": SESSION,
        "hooks_daemon_hostname": "runner",
    }


def _decide(tmp_path: Path, handler: UsageSpawnCutoffHandler, hook: dict[str, Any]) -> Any:
    with patch.object(ProjectContext, "daemon_untracked_dir", return_value=tmp_path):
        if not handler.matches(hook):
            return None
        return handler.handle(hook)


class TestInit:
    def test_identity_priority_and_scope(self) -> None:
        handler = UsageSpawnCutoffHandler()
        assert handler.name == HandlerID.USAGE_SPAWN_CUTOFF.display_name
        assert handler.priority == Priority.USAGE_SPAWN_CUTOFF
        assert handler.priority > Priority.USAGE_PAUSE_TOOL_GATE
        assert handler.terminal is True
        assert handler.scope == HandlerScope.MAIN
        assert HandlerTag.BLOCKING in handler.tags
        assert HandlerTag.SAFETY not in handler.tags

    def test_on_by_default(self) -> None:
        assert UsageSpawnCutoffHandler().get_default_enabled() is True


class TestSpawnsAreDenied:
    @pytest.mark.parametrize(
        ("hook", "kind"),
        [
            (_hook("Agent", prompt="x"), "sub-agent"),
            (_hook("Task", prompt="x"), "sub-agent"),
            (_hook("Workflow"), "workflow"),
            (_hook("Bash", command="pytest", run_in_background=True), "background Bash"),
        ],
    )
    def test_each_spawn_kind_is_denied_at_the_cutoff(
        self, tmp_path: Path, hook: dict[str, Any], kind: str
    ) -> None:
        result = _decide(tmp_path, _handler(95.0), hook)
        assert result is not None
        assert result.decision == Decision.DENY
        assert kind in result.reason

    def test_the_deny_does_not_halt_the_turn(self, tmp_path: Path) -> None:
        result = _decide(tmp_path, _handler(), _hook())
        assert result is not None
        assert result.halt_turn is False

    def test_the_reason_names_window_percent_threshold_and_the_wind_up(
        self, tmp_path: Path
    ) -> None:
        result = _decide(tmp_path, _handler(five=10.0, seven=97.4), _hook())
        assert result is not None
        reason = result.reason
        assert RuleID.USAGE_SPAWN_CUTOFF in reason
        assert "7-day" in reason
        assert "97%" in reason
        assert "95%" in reason
        for step in ("harvest", "commit and push", "journal"):
            assert step in reason


class TestAllowed:
    @pytest.mark.parametrize(
        "hook",
        [
            _hook("Bash", command="ls"),
            _hook("Bash", command="ls", run_in_background=False),
            _hook("Read", file_path="/x"),
            _hook("Edit", file_path="/x"),
            _hook("SendMessage"),
            _hook("TaskStop"),
        ],
    )
    def test_non_spawning_tools_are_allowed_at_the_cutoff(
        self, tmp_path: Path, hook: dict[str, Any]
    ) -> None:
        assert _decide(tmp_path, _handler(99.0), hook) is None

    def test_below_the_threshold_is_allowed(self, tmp_path: Path) -> None:
        assert _decide(tmp_path, _handler(94.9), _hook()) is None

    def test_a_stale_snapshot_is_allowed(self, tmp_path: Path) -> None:
        stale = NOW - EARLY_READING_MAX_AGE_SECONDS - 1
        assert _decide(tmp_path, _handler(99.0, observed_at=stale), _hook()) is None

    def test_no_snapshot_is_allowed(self, tmp_path: Path) -> None:
        assert _decide(tmp_path, _handler(None), _hook()) is None

    def test_the_owners_override_allows(self, tmp_path: Path) -> None:
        write_usage_override(tmp_path, SESSION, until=NOW + 3600, now=NOW)
        assert _decide(tmp_path, _handler(99.0), _hook()) is None

    def test_disabled_in_config_allows(self, tmp_path: Path) -> None:
        config = Config(usage_spawn_cutoff=UsageSpawnCutoffConfig(enabled=False))
        assert _decide(tmp_path, _handler(99.0, config=config), _hook()) is None

    def test_a_host_ceiling_at_or_below_the_cutoff_stands_it_down(self, tmp_path: Path) -> None:
        config = Config(
            hosts={"runner": HostConfig(usage_ceiling=UsageCeilingConfig(max_used_percent=90))}
        )
        assert _decide(tmp_path, _handler(92.0, config=config), _hook()) is None

    def test_a_read_failure_allows(self, tmp_path: Path) -> None:
        def boom() -> Config:
            raise RuntimeError("config")

        handler = UsageSpawnCutoffHandler()
        handler._env = UsageEnvironment(
            clock=lambda: NOW, config_loader=boom, usage_loader=lambda _n: None
        )
        assert _decide(tmp_path, handler, _hook()) is None

    def test_a_cutoff_that_clears_between_matches_and_handle_allows(self, tmp_path: Path) -> None:
        handler = _handler(99.0)
        hook = _hook()
        with patch.object(ProjectContext, "daemon_untracked_dir", return_value=tmp_path):
            assert handler.matches(hook) is True
            write_usage_override(tmp_path, SESSION, until=NOW + 3600, now=NOW)
            assert handler.handle(hook).decision == Decision.ALLOW


class TestNoLoopWithTheLongRunningGuard:
    """Review I1: the cutoff and long_running_command_guard must not send the agent in a circle."""

    @staticmethod
    def _verdict(tmp_path: Path, hook: dict[str, Any]) -> list[Decision]:
        from claude_code_hooks_daemon.handlers.pre_tool_use.long_running_command_guard import (
            LongRunningCommandGuardHandler,
        )

        cutoff = _handler(96.0)
        guard = LongRunningCommandGuardHandler()
        guard._spawn_env = cutoff._env
        decisions: list[Decision] = []
        with patch.object(ProjectContext, "daemon_untracked_dir", return_value=tmp_path):
            for handler in (cutoff, guard):
                if handler.matches(hook):
                    decisions.append(handler.handle(hook).decision)
        return decisions

    def test_a_long_foreground_command_and_its_background_retry_do_not_both_deny(
        self, tmp_path: Path
    ) -> None:
        foreground = _hook("Bash", command="pytest tests/unit -q")
        background = _hook("Bash", command="pytest tests/unit -q", run_in_background=True)
        foreground_verdict = self._verdict(tmp_path, foreground)
        background_verdict = self._verdict(tmp_path, background)
        assert Decision.DENY in background_verdict
        assert Decision.DENY not in foreground_verdict

    def test_the_background_deny_names_the_foreground_way_out(self, tmp_path: Path) -> None:
        hook = _hook("Bash", command="pytest tests/unit -q", run_in_background=True)
        result = _decide(tmp_path, _handler(96.0), hook)
        assert result is not None
        assert "foreground" in result.reason
        assert "long_running_command_guard" in result.reason


class TestGuidance:
    def test_one_rule_backs_the_deny(self) -> None:
        rules = UsageSpawnCutoffHandler().get_rules()
        assert [rule.rule_id for rule in rules] == [RuleID.USAGE_SPAWN_CUTOFF]

    def test_claude_md_guidance_names_the_spawns_and_the_override(self) -> None:
        text = UsageSpawnCutoffHandler().get_claude_md() or ""
        for term in ("Agent", "Workflow", "run_in_background", "usage-pause clear", "95%"):
            assert term in text

    def test_acceptance_tests_are_declared(self) -> None:
        assert UsageSpawnCutoffHandler().get_acceptance_tests()
