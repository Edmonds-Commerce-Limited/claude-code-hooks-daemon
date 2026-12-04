"""Tests for the usage-reading seams (Plan 00479 Task 7.1)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from claude_code_hooks_daemon.config.models import Config
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.core.usage_snapshot import UsageSnapshot
from claude_code_hooks_daemon.utils import usage_environment
from claude_code_hooks_daemon.utils.usage_environment import (
    UsageEnvironment,
    default_usage_loader,
    load_project_config,
)


class TestLoadProjectConfig:
    def test_loads_the_project_yaml(self, tmp_path: Path) -> None:
        (tmp_path / ".claude").mkdir()
        loaded = Config()
        with (
            patch.object(ProjectContext, "project_root", return_value=tmp_path),
            patch.object(usage_environment, "load_config_cached", return_value=loaded) as cached,
        ):
            assert load_project_config() is loaded
        cached.assert_called_once_with(tmp_path / ".claude" / "hooks-daemon.yaml")

    def test_no_project_context_reads_the_defaults(self) -> None:
        with patch.object(ProjectContext, "project_root", side_effect=RuntimeError("no context")):
            assert load_project_config() == Config()

    def test_an_unreadable_config_reads_the_defaults(self, tmp_path: Path) -> None:
        with (
            patch.object(ProjectContext, "project_root", return_value=tmp_path),
            patch.object(usage_environment, "load_config_cached", side_effect=OSError("io")),
        ):
            assert load_project_config() == Config()


class TestDefaultUsageLoader:
    def test_reads_the_daemon_snapshot_at_now(self) -> None:
        snapshot = UsageSnapshot(five_hour=None, seven_day=None)
        with patch.object(usage_environment, "latest_usage", return_value=snapshot) as latest:
            assert default_usage_loader(12.0) is snapshot
        latest.assert_called_once_with(now=12.0)


class TestUsageEnvironment:
    def test_defaults_are_the_live_seams(self) -> None:
        env = UsageEnvironment()
        assert env.config_loader is load_project_config
        assert env.usage_loader is default_usage_loader
        assert isinstance(env.clock(), float)

    def test_seams_can_be_substituted(self) -> None:
        env = UsageEnvironment(
            clock=lambda: 5.0, config_loader=Config, usage_loader=lambda _n: None
        )
        assert env.clock() == 5.0
        assert env.usage_loader(5.0) is None
