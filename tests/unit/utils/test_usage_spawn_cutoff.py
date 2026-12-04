"""Tests for reading the live spawn cutoff for a session (Plan 00479 Task 7.1)."""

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
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.core.usage_snapshot import UsageSnapshot, UsageWindow
from claude_code_hooks_daemon.utils.usage_environment import UsageEnvironment
from claude_code_hooks_daemon.utils.usage_pause import override_path, write_usage_override
from claude_code_hooks_daemon.utils.usage_pause_gate import EARLY_READING_MAX_AGE_SECONDS
from claude_code_hooks_daemon.utils.usage_spawn_cutoff import active_spawn_cutoff

NOW = 1_790_000_000.0
SESSION = "sess-1"


def _env(
    five: float | None = 98.0,
    *,
    config: Config | None = None,
    observed_at: float = NOW,
) -> UsageEnvironment:
    snapshot = UsageSnapshot(
        five_hour=None if five is None else UsageWindow(five, int(NOW + 3600), observed_at),
        seven_day=None,
    )
    loaded = config or Config()
    return UsageEnvironment(
        clock=lambda: NOW, config_loader=lambda: loaded, usage_loader=lambda _n: snapshot
    )


def _hook(**extra: Any) -> dict[str, Any]:
    return {
        "tool_name": "Agent",
        "tool_input": {},
        "session_id": SESSION,
        "hooks_daemon_hostname": "runner",
        **extra,
    }


def _active(tmp_path: Path, env: UsageEnvironment, hook: dict[str, Any] | None = None) -> Any:
    with patch.object(ProjectContext, "daemon_untracked_dir", return_value=tmp_path):
        return active_spawn_cutoff(hook or _hook(), env)


class TestActive:
    def test_a_window_at_the_cutoff_is_active(self, tmp_path: Path) -> None:
        cutoff = _active(tmp_path, _env(98.0))
        assert cutoff is not None
        assert (cutoff.window, cutoff.threshold) == ("five_hour", 97.0)

    def test_below_the_cutoff_is_not(self, tmp_path: Path) -> None:
        assert _active(tmp_path, _env(96.0)) is None

    def test_a_project_threshold_below_the_default_applies(self, tmp_path: Path) -> None:
        config = Config.model_validate({"usage_spawn_cutoff": {"five_hour": 90}})
        cutoff = _active(tmp_path, _env(92.0, config=config))
        assert cutoff is not None
        assert cutoff.threshold == 90.0

    def test_no_snapshot_is_not(self, tmp_path: Path) -> None:
        env = UsageEnvironment(
            clock=lambda: NOW, config_loader=Config, usage_loader=lambda _n: None
        )
        assert _active(tmp_path, env) is None

    def test_a_stale_reading_is_not(self, tmp_path: Path) -> None:
        stale = NOW - EARLY_READING_MAX_AGE_SECONDS - 1
        assert _active(tmp_path, _env(99.0, observed_at=stale)) is None

    def test_disabled_in_config_is_not(self, tmp_path: Path) -> None:
        config = Config(usage_spawn_cutoff=UsageSpawnCutoffConfig(enabled=False))
        assert _active(tmp_path, _env(99.0, config=config)) is None

    def test_a_host_block_replaces_the_top_level_threshold(self, tmp_path: Path) -> None:
        config = Config(
            hosts={"runner": HostConfig(usage_spawn_cutoff=UsageSpawnCutoffConfig(five_hour=99))}
        )
        assert _active(tmp_path, _env(98.0, config=config)) is None

    def test_the_handler_switched_off_means_no_cutoff(self, tmp_path: Path) -> None:
        """Review I2: the handler's own switch turns the cutoff off everywhere it is read."""
        config = Config.model_validate(
            {"handlers": {"pre_tool_use": {"usage_spawn_cutoff": {"enabled": False}}}}
        )
        assert _active(tmp_path, _env(99.0, config=config)) is None

    def test_the_handler_excluded_by_disable_tags_means_no_cutoff(self, tmp_path: Path) -> None:
        config = Config.model_validate(
            {"handlers": {"pre_tool_use": {"disable_tags": ["workflow"]}}}
        )
        assert _active(tmp_path, _env(99.0, config=config)) is None

    def test_the_handler_enabled_explicitly_keeps_the_cutoff(self, tmp_path: Path) -> None:
        config = Config.model_validate(
            {"handlers": {"pre_tool_use": {"usage_spawn_cutoff": {"enabled": True}}}}
        )
        assert _active(tmp_path, _env(99.0, config=config)) is not None

    def test_a_host_ceiling_at_or_below_the_cutoff_owns_the_window(self, tmp_path: Path) -> None:
        config = Config(
            hosts={"runner": HostConfig(usage_ceiling=UsageCeilingConfig(max_used_percent=90))}
        )
        assert _active(tmp_path, _env(98.0, config=config)) is None


class TestOverride:
    def test_the_owners_override_clears_the_cutoff(self, tmp_path: Path) -> None:
        write_usage_override(tmp_path, SESSION, until=NOW + 3600, now=NOW)
        assert _active(tmp_path, _env(99.0)) is None

    def test_another_sessions_override_does_not(self, tmp_path: Path) -> None:
        write_usage_override(tmp_path, "someone-else", until=NOW + 3600, now=NOW)
        assert _active(tmp_path, _env(99.0)) is not None

    def test_an_expired_override_does_not(self, tmp_path: Path) -> None:
        write_usage_override(tmp_path, SESSION, until=NOW - 10, now=NOW - 3600)
        assert _active(tmp_path, _env(99.0)) is not None

    def test_an_unreadable_override_marker_still_clears_it(self, tmp_path: Path) -> None:
        # A directory in the marker's place cannot be read: an override with no known end.
        override_path(tmp_path, SESSION).mkdir(parents=True)
        assert _active(tmp_path, _env(99.0)) is None

    def test_a_malformed_override_marker_is_no_override(self, tmp_path: Path) -> None:
        marker = override_path(tmp_path, SESSION)
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text("not json", encoding="utf-8")
        assert _active(tmp_path, _env(99.0)) is not None


class TestFailsOpen:
    def test_no_session_id_is_not_active(self, tmp_path: Path) -> None:
        assert _active(tmp_path, _env(99.0), _hook(session_id="")) is None

    def test_synthetic_traffic_is_never_cut_off(self, tmp_path: Path) -> None:
        hook = _hook(synthetic_source="playbook-probe")
        assert _active(tmp_path, _env(99.0), hook) is None

    def test_no_project_context_is_not_active(self) -> None:
        with patch.object(
            ProjectContext, "daemon_untracked_dir", side_effect=RuntimeError("no context")
        ):
            assert active_spawn_cutoff(_hook(), _env(99.0)) is None

    def test_an_unreadable_snapshot_is_not_active(self, tmp_path: Path) -> None:
        def boom(_now: float) -> UsageSnapshot | None:
            raise OSError("disk")

        env = UsageEnvironment(clock=lambda: NOW, config_loader=Config, usage_loader=boom)
        assert _active(tmp_path, env) is None

    @pytest.mark.parametrize("error", [RuntimeError("x"), ValueError("y"), KeyError("z")])
    def test_any_evaluation_error_is_not_active_and_is_logged(
        self, tmp_path: Path, error: Exception, caplog: pytest.LogCaptureFixture
    ) -> None:
        def boom() -> Config:
            raise error

        env = UsageEnvironment(clock=lambda: NOW, config_loader=boom, usage_loader=lambda _n: None)
        assert _active(tmp_path, env) is None
        assert any("spawn cutoff" in record.getMessage() for record in caplog.records)
