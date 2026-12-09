"""Tests for DaemonController."""

import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch

import pytest
from tests.dispatch_timeouts import DispatchTestTimeout

from claude_code_hooks_daemon.config.models import ChainConfig, VerdictLogConfig
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core.bounded_dispatch import (
    DispatchTimeout,
    get_default_dispatcher,
    reset_default_dispatcher_for_tests,
)
from claude_code_hooks_daemon.core.chain import DISPATCH_SATURATED_REASON, ChainExecutionResult
from claude_code_hooks_daemon.core.data_layer import reset_data_layer
from claude_code_hooks_daemon.core.event import EventType, HookEvent
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.daemon.controller import (
    DaemonController,
    DaemonStats,
    get_controller,
    reset_controller,
)
from claude_code_hooks_daemon.daemon.project_handler_health import ProjectHandlerHealthState
from claude_code_hooks_daemon.handlers.session_start.project_handler_load_checker import (
    ProjectHandlerLoadCheckerHandler,
)


class TestDaemonStats:
    """Tests for DaemonStats class."""

    @pytest.fixture
    def stats(self) -> DaemonStats:
        """Create a DaemonStats instance."""
        return DaemonStats()

    def test_stats_initialization(self, stats: DaemonStats) -> None:
        """Stats initialize with default values."""
        assert stats.requests_processed == 0
        assert stats.requests_by_event == {}
        assert stats.total_processing_time_ms == 0.0
        assert stats.errors == 0
        assert stats.last_request_time is None
        assert isinstance(stats.start_time, datetime)

    def test_record_request(self, stats: DaemonStats) -> None:
        """Recording a request updates stats."""
        stats.record_request("PreToolUse", 10.5)

        assert stats.requests_processed == 1
        assert stats.requests_by_event["PreToolUse"] == 1
        assert stats.total_processing_time_ms == 10.5
        assert stats.last_request_time is not None

    def test_record_multiple_requests(self, stats: DaemonStats) -> None:
        """Recording multiple requests accumulates stats."""
        stats.record_request("PreToolUse", 10.0)
        stats.record_request("PreToolUse", 20.0)
        stats.record_request("PostToolUse", 15.0)

        assert stats.requests_processed == 3
        assert stats.requests_by_event["PreToolUse"] == 2
        assert stats.requests_by_event["PostToolUse"] == 1
        assert stats.total_processing_time_ms == 45.0

    def test_record_error(self, stats: DaemonStats) -> None:
        """Recording an error increments error count."""
        assert stats.errors == 0

        stats.record_error()
        assert stats.errors == 1

        stats.record_error()
        assert stats.errors == 2

    def test_uptime_seconds(self, stats: DaemonStats) -> None:
        """Uptime seconds returns time since start."""
        uptime = stats.uptime_seconds
        assert uptime >= 0.0
        assert uptime < 1.0  # Test should run fast

    def test_avg_processing_time_ms(self, stats: DaemonStats) -> None:
        """Average processing time calculated correctly."""
        stats.record_request("PreToolUse", 10.0)
        stats.record_request("PostToolUse", 20.0)

        assert stats.avg_processing_time_ms == 15.0

    def test_avg_processing_time_ms_no_requests(self, stats: DaemonStats) -> None:
        """Average processing time is 0 when no requests."""
        assert stats.avg_processing_time_ms == 0.0

    def test_to_dict(self, stats: DaemonStats) -> None:
        """Stats can be converted to dictionary."""
        stats.record_request("PreToolUse", 10.0)

        result = stats.to_dict()

        assert isinstance(result, dict)
        assert "start_time" in result
        assert "uptime_seconds" in result
        assert "requests_processed" in result
        assert result["requests_processed"] == 1
        assert "requests_by_event" in result
        assert "avg_processing_time_ms" in result
        assert "errors" in result
        assert "last_request_time" in result

    def test_to_dict_with_no_last_request(self, stats: DaemonStats) -> None:
        """to_dict handles None last_request_time."""
        result = stats.to_dict()

        assert result["last_request_time"] is None


class TestDaemonController:
    """Tests for DaemonController class."""

    def teardown_method(self) -> None:
        """Reset ProjectContext after each test."""
        ProjectContext.reset()

    @pytest.fixture
    def workspace_root(self, tmp_path: Path) -> Path:
        """Create a workspace root with config file for testing."""
        workspace = tmp_path / "test-workspace"
        claude_dir = workspace / ".claude"
        claude_dir.mkdir(parents=True)
        config_file = claude_dir / "hooks-daemon.yaml"
        config_file.write_text(
            "version: '1.0'\n"
            "daemon:\n"
            "  idle_timeout_seconds: 600\n"
            "  log_level: INFO\n"
            "handlers:\n"
            "  pre_tool_use: {}\n"
        )
        return workspace

    @pytest.fixture
    def controller(self) -> DaemonController:
        """Create a DaemonController instance."""
        return DaemonController()

    def test_controller_initialization(self, controller: DaemonController) -> None:
        """Controller initializes with default state."""
        assert controller.is_initialised is False
        assert controller.get_stats().requests_processed == 0

    def test_controller_initialization_with_config(self) -> None:
        """Controller can be initialized with config."""
        config = Mock()
        controller = DaemonController(config=config)

        assert controller._config is config

    def test_initialise(self, controller: DaemonController, workspace_root: Path) -> None:
        """Initialise discovers and registers handlers."""
        # Mock git commands for ProjectContext initialization
        with patch("subprocess.run") as mock_run:
            mock_run.side_effect = [
                Mock(returncode=0, stdout="/tmp/test\n"),  # git rev-parse --show-toplevel
                Mock(returncode=0, stdout="git@github.com:test/repo.git\n"),  # git remote get-url
                Mock(returncode=0, stdout="/tmp/test\n"),  # git rev-parse (again for toplevel)
            ]
            controller.initialise(workspace_root=workspace_root)

        assert controller.is_initialised is True

    def test_initialise_only_once(self, controller: DaemonController, workspace_root: Path) -> None:
        """Initialise only runs once."""
        with patch("subprocess.run") as mock_run:
            mock_run.side_effect = [
                Mock(returncode=0, stdout="/tmp/test\n"),
                Mock(returncode=0, stdout="git@github.com:test/repo.git\n"),
                Mock(returncode=0, stdout="/tmp/test\n"),
            ]
            controller.initialise(workspace_root=workspace_root)
        assert controller.is_initialised is True

        # Second call should be a no-op (doesn't call ProjectContext.initialize again)
        controller.initialise(workspace_root=workspace_root)
        assert controller.is_initialised is True

    def test_initialise_with_handler_config(
        self, controller: DaemonController, workspace_root: Path
    ) -> None:
        """Initialise accepts handler configuration."""
        handler_config: dict[str, dict[str, dict[str, Any]]] = {
            "pre_tool_use": {"destructive_git": {"enabled": True, "priority": 10}}
        }

        with patch("subprocess.run") as mock_run:
            mock_run.side_effect = [
                Mock(returncode=0, stdout="/tmp/test\n"),
                Mock(returncode=0, stdout="git@github.com:test/repo.git\n"),
                Mock(returncode=0, stdout="/tmp/test\n"),
            ]
            controller.initialise(handler_config=handler_config, workspace_root=workspace_root)

        assert controller.is_initialised is True

    def test_initialise_fails_without_workspace_root(self, controller: DaemonController) -> None:
        """Initialise FAIL FAST if workspace_root not provided."""
        with pytest.raises(ValueError, match="workspace_root is required"):
            controller.initialise()

    def test_process_event(self, controller: DaemonController, workspace_root: Path) -> None:
        """Process event routes to handler chain."""
        # Pre-initialize controller
        with patch("subprocess.run") as mock_run:
            mock_run.side_effect = [
                Mock(returncode=0, stdout="/tmp/test\n"),
                Mock(returncode=0, stdout="git@github.com:test/repo.git\n"),
                Mock(returncode=0, stdout="/tmp/test\n"),
            ]
            controller.initialise(workspace_root=workspace_root)

        # Create a minimal HookEvent using correct field names
        from claude_code_hooks_daemon.core.event import HookInput

        event = HookEvent(
            event_type=EventType.PRE_TOOL_USE,
            hook_input=HookInput(
                tool_name="Bash",
                tool_input={"command": "ls"},
                transcript_path="/tmp/transcript.jsonl",
            ),
        )

        result = controller.process_event(event)

        assert isinstance(result, ChainExecutionResult)
        assert result.result is not None
        assert result.execution_time_ms >= 0

    def test_process_event_reports_the_tool_to_the_repl_sighting_recorder(
        self, controller: DaemonController, workspace_root: Path
    ) -> None:
        """Plan 00650 Task 5.3: every PreToolUse is offered to the REPL recorder."""
        with patch("subprocess.run") as mock_run:
            mock_run.side_effect = [
                Mock(returncode=0, stdout="/tmp/test\n"),
                Mock(returncode=0, stdout="git@github.com:test/repo.git\n"),
                Mock(returncode=0, stdout="/tmp/test\n"),
            ]
            controller.initialise(workspace_root=workspace_root)
        recorder = Mock()
        controller._repl_sighting = recorder

        from claude_code_hooks_daemon.core.event import HookInput

        event = HookEvent(
            event_type=EventType.PRE_TOOL_USE,
            hook_input=HookInput(
                tool_name="REPL",
                tool_input={"code": "1"},
                session_id="session-xyz",
                transcript_path="/tmp/transcript.jsonl",
            ),
        )

        controller.process_event(event)

        recorder.observe.assert_called_once_with(
            event_type=EventType.PRE_TOOL_USE, tool_name="REPL", session_id="session-xyz"
        )

    def test_process_event_auto_initialise_fails_without_workspace(
        self, controller: DaemonController
    ) -> None:
        """Process event FAIL FAST if auto-initialize attempted without workspace_root."""
        from claude_code_hooks_daemon.core.event import HookInput

        assert controller.is_initialised is False

        event = HookEvent(
            event_type=EventType.PRE_TOOL_USE,
            hook_input=HookInput(
                tool_name="Bash",
                tool_input={"command": "ls"},
                transcript_path="/tmp/transcript.jsonl",
            ),
        )

        # Auto-initialization without workspace_root should FAIL FAST (raise exception)
        with pytest.raises(ValueError, match="workspace_root is required"):
            controller.process_event(event)

    def test_process_event_records_stats(
        self, controller: DaemonController, workspace_root: Path
    ) -> None:
        """Process event records statistics."""
        # Pre-initialize controller
        with patch("subprocess.run") as mock_run:
            mock_run.side_effect = [
                Mock(returncode=0, stdout="/tmp/test\n"),
                Mock(returncode=0, stdout="git@github.com:test/repo.git\n"),
                Mock(returncode=0, stdout="/tmp/test\n"),
            ]
            controller.initialise(workspace_root=workspace_root)

        from claude_code_hooks_daemon.core.event import HookInput

        event = HookEvent(
            event_type=EventType.PRE_TOOL_USE,
            hook_input=HookInput(
                tool_name="Bash",
                tool_input={"command": "ls"},
                transcript_path="/tmp/transcript.jsonl",
            ),
        )

        controller.process_event(event)

        stats = controller.get_stats()
        assert stats.requests_processed == 1
        assert stats.requests_by_event["PreToolUse"] == 1

    def test_process_event_returns_valid_result(
        self, controller: DaemonController, workspace_root: Path
    ) -> None:
        """Process event returns a valid ChainExecutionResult."""
        # Properly initialize controller
        with patch("subprocess.run") as mock_run:
            mock_run.side_effect = [
                Mock(returncode=0, stdout="/tmp/test\n"),
                Mock(returncode=0, stdout="git@github.com:test/repo.git\n"),
                Mock(returncode=0, stdout="/tmp/test\n"),
            ]
            controller.initialise(workspace_root=workspace_root)

        from claude_code_hooks_daemon.core.event import HookInput

        event = HookEvent(
            event_type=EventType.PRE_TOOL_USE,
            hook_input=HookInput(
                tool_name="Bash",
                tool_input={"command": "ls"},
                transcript_path="/tmp/transcript.jsonl",
            ),
        )

        result = controller.process_event(event)

        # Should return a valid result
        assert isinstance(result, ChainExecutionResult)
        assert result.result is not None
        assert result.result.decision.value in ["allow", "deny", "block", "error"]
        assert result.execution_time_ms >= 0

    def test_process_request(self, workspace_root: Path) -> None:
        """Process request parses and routes event.

        Routes a command a REAL handler denies, so the assertion below is
        genuinely output-present rather than a valid no-op. This used the
        hello_world canary as its vehicle until Plan 00240 removed it; a real
        blocking handler is a stronger vehicle anyway, because it exercises
        matching and the deny path as well as routing. Nothing is executed —
        the controller only inspects the command.
        """
        from claude_code_hooks_daemon.config.models import DaemonConfig

        controller = DaemonController(config=DaemonConfig())
        # Pre-initialize controller
        with patch("subprocess.run") as mock_run:
            mock_run.side_effect = [
                Mock(returncode=0, stdout="/tmp/test\n"),
                Mock(returncode=0, stdout="git@github.com:test/repo.git\n"),
                Mock(returncode=0, stdout="/tmp/test\n"),
            ]
            controller.initialise(workspace_root=workspace_root)

        request_data = {
            "event": "PreToolUse",
            "hook_input": {
                "tool_name": "Bash",
                "tool_input": {"command": "git reset --hard"},
                "transcript_path": "/tmp/transcript.jsonl",
            },
        }

        response = controller.process_request(request_data)

        assert isinstance(response, dict)
        # A real handler denied it, so the response must carry a decision.
        assert "result" in response or "hookSpecificOutput" in response or "decision" in response

    def test_process_request_invalid_data(
        self, controller: DaemonController, workspace_root: Path
    ) -> None:
        """Process request handles invalid data."""
        # Pre-initialize controller
        with patch("subprocess.run") as mock_run:
            mock_run.side_effect = [
                Mock(returncode=0, stdout="/tmp/test\n"),
                Mock(returncode=0, stdout="git@github.com:test/repo.git\n"),
                Mock(returncode=0, stdout="/tmp/test\n"),
            ]
            controller.initialise(workspace_root=workspace_root)

        request_data = {
            "invalid": "data",
        }

        response = controller.process_request(request_data)

        assert isinstance(response, dict)
        # Should contain error response in some form
        assert "result" in response or "decision" in response or "hookSpecificOutput" in response

    def test_get_stats(self, controller: DaemonController) -> None:
        """Get stats returns current statistics."""
        stats = controller.get_stats()

        assert isinstance(stats, DaemonStats)
        assert stats.requests_processed == 0

    def test_get_health(self, controller: DaemonController) -> None:
        """Get health returns health information."""
        health = controller.get_health()

        assert isinstance(health, dict)
        assert "status" in health
        assert health["status"] == "healthy"
        assert "initialised" in health
        assert "stats" in health
        assert "handlers" in health

    def test_get_health_source_fingerprint_is_none_before_initialise(
        self, controller: DaemonController
    ) -> None:
        """Plan 00371: source_fingerprint key is present but None pre-initialise."""
        health = controller.get_health()

        assert "source_fingerprint" in health
        assert health["source_fingerprint"] is None

    def test_get_health_source_fingerprint_set_after_initialise(
        self, controller: DaemonController, workspace_root: Path
    ) -> None:
        """Plan 00371: after initialise(), source_fingerprint matches the
        daemon-identity fingerprint computed with no extra roots (this
        fixture's workspace_root has no project_handlers_config passed)."""
        from claude_code_hooks_daemon.daemon.source_fingerprint import (
            compute_daemon_identity_fingerprint,
        )

        with patch("subprocess.run") as mock_run:
            mock_run.side_effect = [
                Mock(returncode=0, stdout="/tmp/test\n"),
                Mock(returncode=0, stdout="git@github.com:test/repo.git\n"),
                Mock(returncode=0, stdout="/tmp/test\n"),
            ]
            controller.initialise(workspace_root=workspace_root)

        health = controller.get_health()

        assert health["source_fingerprint"] == compute_daemon_identity_fingerprint()

    def test_get_health_config_fingerprint_is_none_before_initialise(
        self, controller: DaemonController
    ) -> None:
        """Plan 00415: config_fingerprint key is present but None pre-initialise."""
        health = controller.get_health()

        assert "config_fingerprint" in health
        assert health["config_fingerprint"] is None

    def test_get_health_reports_the_config_fingerprint_it_was_bound_with(
        self, controller: DaemonController, workspace_root: Path
    ) -> None:
        """Plan 00415: the fingerprint passed at initialise() is reported unchanged."""
        with patch("subprocess.run") as mock_run:
            mock_run.side_effect = [
                Mock(returncode=0, stdout="/tmp/test\n"),
                Mock(returncode=0, stdout="git@github.com:test/repo.git\n"),
                Mock(returncode=0, stdout="/tmp/test\n"),
            ]
            controller.initialise(workspace_root=workspace_root, config_fingerprint="f" * 64)

        assert controller.get_health()["config_fingerprint"] == "f" * 64

    def test_get_handlers(self, controller: DaemonController, workspace_root: Path) -> None:
        """Get handlers returns handler details."""
        with patch("subprocess.run") as mock_run:
            mock_run.side_effect = [
                Mock(returncode=0, stdout="/tmp/test\n"),
                Mock(returncode=0, stdout="git@github.com:test/repo.git\n"),
                Mock(returncode=0, stdout="/tmp/test\n"),
            ]
            controller.initialise(workspace_root=workspace_root)

        handlers = controller.get_handlers()

        assert isinstance(handlers, dict)
        # Should have handler entries for various events
        # (depends on discovered handlers, so just check structure)
        for event_type, handler_list in handlers.items():
            assert isinstance(event_type, str)
            assert isinstance(handler_list, list)
            for handler_info in handler_list:
                assert "name" in handler_info
                assert "class" in handler_info
                assert "priority" in handler_info
                assert "terminal" in handler_info

    def test_get_router(self, controller: DaemonController) -> None:
        """Get router returns event router."""
        router = controller.get_router()

        assert router is not None
        assert router is controller._router

    def test_get_registry(self, controller: DaemonController) -> None:
        """Get registry returns handler registry."""
        registry = controller.get_registry()

        assert registry is not None
        assert registry is controller._registry

    def test_initialise_with_project_context_already_initialized(
        self, controller: DaemonController, workspace_root: Path
    ) -> None:
        """Initialise handles ProjectContext already initialized."""
        # Pre-initialize ProjectContext
        config_path = workspace_root / ".claude" / "hooks-daemon.yaml"
        with patch("subprocess.run") as mock_run:
            mock_run.side_effect = [
                Mock(returncode=0, stdout=str(workspace_root) + "\n"),
                Mock(returncode=0, stdout="git@github.com:test/repo.git\n"),
                Mock(returncode=0, stdout=str(workspace_root) + "\n"),
            ]
            ProjectContext.initialize(config_path)

        assert ProjectContext._initialized is True

        # Now initialize controller - should hit "already initialized" branch
        controller.initialise(workspace_root=workspace_root)

        assert controller.is_initialised is True

    def test_process_event_handles_handler_exception(self, workspace_root: Path) -> None:
        """Process event handles exceptions from handler chain in strict mode.

        Regression test for Plan 00466 N24: this used to build the
        controller as ``DaemonController(config=DaemonConfig(strict_mode=True))``,
        a construction the real daemon never performs — its constructor
        `config` parameter is never populated on the real startup path (see
        the comment in ``DaemonController.__init__``). That let this test
        pass while ``strict_mode`` stayed inert in every real install. It now
        goes through ``get_controller()`` (the real daemon's own accessor)
        plus ``initialise(strict_mode=True)`` — the narrow config-slice DI
        idiom ``_build_initialised_controller`` (``daemon/cli.py``) actually
        uses, mirroring ``chain``/``verdict_log``.
        """
        from typing import Any

        from claude_code_hooks_daemon.constants import HandlerID, Priority
        from claude_code_hooks_daemon.core import Handler, HookResult
        from claude_code_hooks_daemon.core.event import HookInput

        # Create a handler that raises an exception. Not tagged
        # SAFETY+BLOCKING, so a deny here is evidence of strict_mode
        # specifically (Plan 00466 N24 Part 2 is exercised separately in
        # tests/unit/core/test_chain.py).
        class ExplodingHandler(Handler):
            def __init__(self) -> None:
                super().__init__(
                    handler_id=HandlerID.DESTRUCTIVE_GIT,
                    priority=Priority.DESTRUCTIVE_GIT,
                    terminal=False,
                )

            def matches(self, hook_input: dict[str, Any]) -> bool:
                return True

            def handle(self, hook_input: dict[str, Any]) -> HookResult:
                raise RuntimeError("Handler exploded")

            def get_claude_md(self) -> str | None:
                return None

            def get_acceptance_tests(self) -> list:
                return []

        reset_controller()
        try:
            controller = get_controller()

            with patch("subprocess.run") as mock_run:
                mock_run.side_effect = [
                    Mock(returncode=0, stdout=str(workspace_root) + "\n"),
                    Mock(returncode=0, stdout="git@github.com:test/repo.git\n"),
                    Mock(returncode=0, stdout=str(workspace_root) + "\n"),
                ]
                controller.initialise(workspace_root=workspace_root, strict_mode=True)

            controller._router.register(EventType.PRE_TOOL_USE, ExplodingHandler())

            event = HookEvent(
                event_type=EventType.PRE_TOOL_USE,
                hook_input=HookInput(
                    tool_name="Bash",
                    tool_input={"command": "ls"},
                    transcript_path="/tmp/transcript.jsonl",
                ),
            )

            # Process event - handler will raise exception
            result = controller.process_event(event)

            # FAIL FAST: Handler crash should BLOCK operation (fail-closed)
            # When protection system is down, default to blocking for safety
            assert result.result.decision.value == "deny"
            assert result.result.reason is not None
            assert "SYSTEM ERROR" in result.result.reason
            assert "crashed" in result.result.reason
            # Check that RuntimeError appears somewhere in context
            assert any("RuntimeError" in ctx for ctx in result.result.context)

            # Stats should record error from the handler
            stats = controller.get_stats()
            assert stats.errors == 1
        finally:
            reset_controller()

    def test_process_event_strict_mode_false_via_initialise_fails_open(
        self, workspace_root: Path
    ) -> None:
        """The negative control: initialise(strict_mode=False) still fails open.

        Pins that the narrow-slice wiring (Plan 00466 N24) actually reaches
        ``process_event`` in both directions, not only the True case above.
        """
        from typing import Any

        from claude_code_hooks_daemon.constants import HandlerID, Priority
        from claude_code_hooks_daemon.core import Handler, HookResult
        from claude_code_hooks_daemon.core.event import HookInput

        class ExplodingHandler(Handler):
            def __init__(self) -> None:
                super().__init__(
                    handler_id=HandlerID.DESTRUCTIVE_GIT,
                    priority=Priority.DESTRUCTIVE_GIT,
                    terminal=False,
                )

            def matches(self, hook_input: dict[str, Any]) -> bool:
                return True

            def handle(self, hook_input: dict[str, Any]) -> HookResult:
                raise RuntimeError("Handler exploded")

            def get_claude_md(self) -> str | None:
                return None

            def get_acceptance_tests(self) -> list:
                return []

        reset_controller()
        try:
            controller = get_controller()

            with patch("subprocess.run") as mock_run:
                mock_run.side_effect = [
                    Mock(returncode=0, stdout=str(workspace_root) + "\n"),
                    Mock(returncode=0, stdout="git@github.com:test/repo.git\n"),
                    Mock(returncode=0, stdout=str(workspace_root) + "\n"),
                ]
                controller.initialise(workspace_root=workspace_root, strict_mode=False)

            controller._router.register(EventType.PRE_TOOL_USE, ExplodingHandler())

            event = HookEvent(
                event_type=EventType.PRE_TOOL_USE,
                hook_input=HookInput(
                    tool_name="Bash",
                    tool_input={"command": "ls"},
                    transcript_path="/tmp/transcript.jsonl",
                ),
            )

            result = controller.process_event(event)

            assert result.result.decision.value == "allow"
            assert any("Handler exception:" in ctx for ctx in result.result.context)
        finally:
            reset_controller()


class TestControllerPluginLoadingEdgeCases:
    """Tests for _load_plugins edge cases in DaemonController."""

    def teardown_method(self) -> None:
        """Reset ProjectContext after each test."""
        ProjectContext.reset()

    @pytest.fixture
    def workspace_root(self, tmp_path: Path) -> Path:
        """Create a workspace root with config file for testing."""
        workspace = tmp_path / "test-workspace"
        claude_dir = workspace / ".claude"
        claude_dir.mkdir(parents=True)
        config_file = claude_dir / "hooks-daemon.yaml"
        config_file.write_text(
            "version: '1.0'\n"
            "daemon:\n"
            "  idle_timeout_seconds: 600\n"
            "  log_level: INFO\n"
            "handlers:\n"
            "  pre_tool_use: {}\n"
        )
        return workspace

    def test_load_plugins_returns_zero_when_no_handlers_loaded(self, workspace_root: Path) -> None:
        """_load_plugins returns 0 when PluginLoader returns empty handlers list."""
        from claude_code_hooks_daemon.config.models import PluginsConfig

        controller = DaemonController()
        plugins_config = PluginsConfig(paths=[], plugins=[])

        result = controller._load_plugins(plugins_config, workspace_root)

        assert result == 0

    def test_load_plugins_crashes_on_handler_with_no_matching_plugin(
        self, workspace_root: Path
    ) -> None:
        """_load_plugins CRASHES when class name doesn't match any plugin config (FAIL FAST)."""
        from claude_code_hooks_daemon.config.models import PluginConfig, PluginsConfig
        from claude_code_hooks_daemon.constants import HandlerID, Priority
        from claude_code_hooks_daemon.core import Handler, HookResult

        # Create a mock handler that won't match any plugin's expected class name
        class UnmatchedHandler(Handler):
            def __init__(self) -> None:
                super().__init__(
                    handler_id=HandlerID.DESTRUCTIVE_GIT,
                    priority=Priority.DESTRUCTIVE_GIT,
                    terminal=False,
                )

            def matches(self, hook_input: dict[str, Any]) -> bool:
                return False

            def handle(self, hook_input: dict[str, Any]) -> HookResult:
                return HookResult.allow()

            def get_claude_md(self) -> str | None:
                return None

            def get_acceptance_tests(self) -> list:
                return []

        plugins_config = PluginsConfig(
            paths=[],
            plugins=[
                PluginConfig(
                    path="some_other_module",
                    event_type="pre_tool_use",
                    enabled=True,
                ),
            ],
        )

        controller = DaemonController()

        # Patch at the module level where PluginLoader is imported inside _load_plugins
        with patch(
            "claude_code_hooks_daemon.plugins.loader.PluginLoader.load_from_plugins_config",
            return_value=[UnmatchedHandler()],
        ):
            # FAIL FAST: Should crash if handler can't be matched to config
            with pytest.raises(RuntimeError, match="Failed to register plugin handler"):
                controller._load_plugins(plugins_config, workspace_root)

    def test_load_plugins_crashes_on_handler_with_invalid_event_type(
        self, workspace_root: Path, tmp_path: Path
    ) -> None:
        """_load_plugins CRASHES when event_type string is invalid (FAIL FAST)."""
        from claude_code_hooks_daemon.config.models import PluginConfig, PluginsConfig
        from claude_code_hooks_daemon.constants import HandlerID, Priority
        from claude_code_hooks_daemon.core import Handler, HookResult

        class SomeModule(Handler):
            def __init__(self) -> None:
                super().__init__(
                    handler_id=HandlerID.DESTRUCTIVE_GIT,
                    priority=Priority.DESTRUCTIVE_GIT,
                    terminal=False,
                )

            def matches(self, hook_input: dict[str, Any]) -> bool:
                return False

            def handle(self, hook_input: dict[str, Any]) -> HookResult:
                return HookResult.allow()

            def get_claude_md(self) -> str | None:
                return None

            def get_acceptance_tests(self) -> list:
                return []

        # Use a valid Pydantic Literal but mock EventType.from_string to raise ValueError
        plugins_config = PluginsConfig(
            paths=[],
            plugins=[
                PluginConfig(
                    path="some_module.py",
                    event_type="pre_tool_use",
                    enabled=True,
                ),
            ],
        )

        controller = DaemonController()

        with (
            patch(
                "claude_code_hooks_daemon.plugins.loader.PluginLoader.load_from_plugins_config",
                return_value=[SomeModule()],
            ),
            patch(
                "claude_code_hooks_daemon.daemon.controller.EventType.from_string",
                side_effect=ValueError("Invalid event type"),
            ),
        ):
            # FAIL FAST: Should crash on invalid event type
            with pytest.raises(RuntimeError, match="Invalid event type"):
                controller._load_plugins(plugins_config, workspace_root)


class TestControllerProcessEventErrors:
    """Tests for process_event error handling."""

    def teardown_method(self) -> None:
        """Reset ProjectContext after each test."""
        ProjectContext.reset()

    @pytest.fixture
    def workspace_root(self, tmp_path: Path) -> Path:
        """Create a workspace root with config file for testing."""
        workspace = tmp_path / "test-workspace"
        claude_dir = workspace / ".claude"
        claude_dir.mkdir(parents=True)
        config_file = claude_dir / "hooks-daemon.yaml"
        config_file.write_text(
            "version: '1.0'\n"
            "daemon:\n"
            "  idle_timeout_seconds: 600\n"
            "  log_level: INFO\n"
            "handlers:\n"
            "  pre_tool_use: {}\n"
        )
        return workspace

    def _make_initialised_controller(self, workspace_root: Path) -> DaemonController:
        """Create and initialise a controller not in degraded mode."""
        controller = DaemonController()

        with (
            patch("subprocess.run") as mock_run,
            patch(
                "claude_code_hooks_daemon.daemon.controller.ConfigValidator.validate",
                return_value=[],
            ),
        ):
            mock_run.side_effect = [
                Mock(returncode=0, stdout="/tmp/test\n"),
                Mock(returncode=0, stdout="git@github.com:test/repo.git\n"),
                Mock(returncode=0, stdout="/tmp/test\n"),
            ]
            controller.initialise(workspace_root=workspace_root)

        assert controller.is_degraded is False
        return controller

    def test_process_event_router_exception_returns_error_result(
        self, workspace_root: Path
    ) -> None:
        """process_event returns a DENY error result for PreToolUse when
        router.route raises an unexpected Exception (Plan 00466 n24 security
        review, B1: the catch-all was fail-open -- an ALLOW -- which read
        "no verdict" as "allowed"; PreToolUse now fails CLOSED instead)."""
        from claude_code_hooks_daemon.core.event import HookInput
        from claude_code_hooks_daemon.core.hook_result import Decision
        from claude_code_hooks_daemon.core.router import EventRouter

        controller = self._make_initialised_controller(workspace_root)

        event = HookEvent(
            event_type=EventType.PRE_TOOL_USE,
            hook_input=HookInput(
                tool_name="Bash",
                tool_input={"command": "ls"},
                transcript_path="/tmp/transcript.jsonl",
            ),
        )

        # Patch route at the class level since EventRouter uses __slots__
        with patch.object(EventRouter, "route", side_effect=RuntimeError("Router exploded")):
            result = controller.process_event(event)

        assert result.result.decision == Decision.DENY
        context_text = " ".join(result.result.context)
        assert "error" in context_text.lower() or "ERROR" in context_text
        assert controller.get_stats().errors == 1

    def test_process_event_records_error_on_handler_crash_in_context(
        self, workspace_root: Path
    ) -> None:
        """process_event records error when handler exception is in result context."""
        from claude_code_hooks_daemon.core.chain import ChainExecutionResult
        from claude_code_hooks_daemon.core.event import HookInput
        from claude_code_hooks_daemon.core.hook_result import HookResult as HR
        from claude_code_hooks_daemon.core.router import EventRouter

        controller = self._make_initialised_controller(workspace_root)

        event = HookEvent(
            event_type=EventType.PRE_TOOL_USE,
            hook_input=HookInput(
                tool_name="Bash",
                tool_input={"command": "ls"},
                transcript_path="/tmp/transcript.jsonl",
            ),
        )

        # Mock route to return result with handler exception in context
        mock_result = ChainExecutionResult(
            result=HR(
                context=["Handler exception: SomeHandler crashed with RuntimeError"],
            ),
            execution_time_ms=1.0,
            handlers_matched=["some-handler"],
        )

        # Patch route at the class level since EventRouter uses __slots__
        with patch.object(EventRouter, "route", return_value=mock_result):
            controller.process_event(event)

        # Stats should record error since context contains "Handler exception:"
        assert controller.get_stats().errors == 1


class TestControllerChainConfig:
    """``daemon.chain`` reaches dispatch (Plan 00242 Phase 3) and the handler
    history records each handler's OWN verdict (Phase 2, lsp_enforcement's
    block-once must not be burnt by another handler's deny)."""

    def teardown_method(self) -> None:
        ProjectContext.reset()
        reset_data_layer()

    @pytest.fixture
    def workspace_root(self, tmp_path: Path) -> Path:
        workspace = tmp_path / "test-workspace"
        claude_dir = workspace / ".claude"
        claude_dir.mkdir(parents=True)
        (claude_dir / "hooks-daemon.yaml").write_text(
            "version: '1.0'\n"
            "daemon:\n"
            "  idle_timeout_seconds: 600\n"
            "  log_level: INFO\n"
            "handlers:\n"
            "  pre_tool_use: {}\n"
        )
        return workspace

    def _initialised_controller(
        self, workspace_root: Path, chain: ChainConfig | None = None
    ) -> DaemonController:
        controller = DaemonController()
        with patch("subprocess.run") as mock_run:
            mock_run.side_effect = [
                Mock(returncode=0, stdout="/tmp/test\n"),
                Mock(returncode=0, stdout="git@github.com:test/repo.git\n"),
                Mock(returncode=0, stdout="/tmp/test\n"),
            ]
            controller.initialise(
                workspace_root=workspace_root,
                verdict_log=VerdictLogConfig(enabled=False),
                chain=chain,
            )
        return controller

    @staticmethod
    def _bash_event(command: str) -> HookEvent:
        from claude_code_hooks_daemon.core.event import HookInput

        return HookEvent(
            event_type=EventType.PRE_TOOL_USE,
            hook_input=HookInput(
                tool_name="Bash",
                tool_input={"command": command},
                transcript_path="/tmp/transcript.jsonl",
                session_id="chain-config-session",
            ),
        )

    # A command two real terminal blockers deny: destructive_git (reset
    # --hard) and pipe_blocker (pytest | tail).
    _TWO_VIOLATIONS = "git reset --hard HEAD~1 && pytest tests/ | tail -5"

    def test_default_short_circuits_on_the_first_deny(self, workspace_root: Path) -> None:
        controller = self._initialised_controller(workspace_root)

        result = controller.process_event(self._bash_event(self._TWO_VIOLATIONS))

        assert result.result.decision.value == "deny"
        assert "Also denied by" not in (result.result.reason or "")
        assert result.terminated_by is not None

    def test_collect_all_reports_every_violation_in_one_response(
        self, workspace_root: Path
    ) -> None:
        controller = self._initialised_controller(
            workspace_root, chain=ChainConfig(collect_all_violations=True)
        )

        result = controller.process_event(self._bash_event(self._TWO_VIOLATIONS))

        reason = result.result.reason or ""
        assert result.result.decision.value == "deny"
        assert "Also denied by:" in reason
        assert result.terminated_by is None
        denied_by = [d.handler for d in result.decisions if d.decision.value == "deny"]
        assert len(denied_by) >= 2, denied_by

    def test_deadline_seconds_reaches_the_router(self, workspace_root: Path) -> None:
        """daemon.chain.deadline_seconds reaches EventRouter.route (Plan 00466 N25)."""
        from claude_code_hooks_daemon.core.hook_result import HookResult
        from claude_code_hooks_daemon.core.router import EventRouter

        controller = self._initialised_controller(
            workspace_root, chain=ChainConfig(deadline_seconds=12.5)
        )

        captured: dict[str, Any] = {}

        def fake_route(
            self: EventRouter,
            event_type: EventType,
            hook_input: dict[str, Any],
            strict_mode: bool = False,
            *,
            collect_all: bool = False,
            deadline_seconds: float | None = None,
            max_safety_input_bytes: int | None = None,
            arrival_time: float | None = None,
            capacity_exempt: bool = False,
        ) -> ChainExecutionResult:
            captured["deadline_seconds"] = deadline_seconds
            return ChainExecutionResult(result=HookResult.allow())

        with patch.object(EventRouter, "route", new=fake_route):
            controller.process_event(self._bash_event("echo hi"))

        assert captured["deadline_seconds"] == 12.5

    def test_max_safety_input_bytes_reaches_the_router(self, workspace_root: Path) -> None:
        """daemon.chain.max_safety_input_bytes reaches EventRouter.route (Plan 00466 N34)."""
        from claude_code_hooks_daemon.core.hook_result import HookResult
        from claude_code_hooks_daemon.core.router import EventRouter

        controller = self._initialised_controller(
            workspace_root, chain=ChainConfig(max_safety_input_bytes=999)
        )

        captured: dict[str, Any] = {}

        def fake_route(
            self: EventRouter,
            event_type: EventType,
            hook_input: dict[str, Any],
            strict_mode: bool = False,
            *,
            collect_all: bool = False,
            deadline_seconds: float | None = None,
            max_safety_input_bytes: int | None = None,
            arrival_time: float | None = None,
            capacity_exempt: bool = False,
        ) -> ChainExecutionResult:
            captured["max_safety_input_bytes"] = max_safety_input_bytes
            return ChainExecutionResult(result=HookResult.allow())

        with patch.object(EventRouter, "route", new=fake_route):
            controller.process_event(self._bash_event("echo hi"))

        assert captured["max_safety_input_bytes"] == 999

    def test_history_records_each_handlers_own_verdict(self, workspace_root: Path) -> None:
        """A handler that ALLOWED must not be recorded as having denied just
        because another handler denied the same call — that is what burnt
        lsp_enforcement's session block-once for someone else's deny."""
        from claude_code_hooks_daemon.core.chain import HandlerVerdict
        from claude_code_hooks_daemon.core.data_layer import get_data_layer
        from claude_code_hooks_daemon.core.hook_result import Decision
        from claude_code_hooks_daemon.core.hook_result import HookResult as HR
        from claude_code_hooks_daemon.core.router import EventRouter

        controller = self._initialised_controller(workspace_root)
        mock_result = ChainExecutionResult(
            result=HR.deny(reason="blocked by the-blocker"),
            handlers_matched=["the-advisor", "the-blocker"],
            handlers_executed=["the-advisor", "the-blocker"],
            decided_by="the-blocker",
            decisions=[
                HandlerVerdict(handler="the-advisor", decision=Decision.ALLOW, terminal=False),
                HandlerVerdict(handler="the-blocker", decision=Decision.DENY, terminal=True),
            ],
        )
        with patch.object(EventRouter, "route", return_value=mock_result):
            controller.process_event(self._bash_event("anything"))

        history = get_data_layer().history
        session = "chain-config-session"
        assert history.count_blocks_by_handler("the-blocker", session_id=session) == 1
        assert history.count_blocks_by_handler("the-advisor", session_id=session) == 0


class TestControllerDispatchSaturation:
    """Plan 00533 (issue #124): ``daemon.chain.max_inflight`` and
    ``slot_wait_seconds`` size the shared dispatcher, and the daemon's exact
    recovery command is judged even while every slot is taken."""

    def teardown_method(self) -> None:
        ProjectContext.reset()
        reset_data_layer()
        reset_default_dispatcher_for_tests()

    @pytest.fixture
    def workspace_root(self, tmp_path: Path) -> Path:
        workspace = tmp_path / "test-workspace"
        claude_dir = workspace / ".claude"
        claude_dir.mkdir(parents=True)
        (claude_dir / "hooks-daemon.yaml").write_text(
            "version: '1.0'\n"
            "daemon:\n"
            "  idle_timeout_seconds: 600\n"
            "  log_level: INFO\n"
            "handlers:\n"
            "  pre_tool_use: {}\n"
        )
        return workspace

    def _initialised_controller(self, workspace_root: Path, chain: ChainConfig) -> DaemonController:
        controller = DaemonController()
        with patch("subprocess.run") as mock_run:
            mock_run.side_effect = [
                Mock(returncode=0, stdout="/tmp/test\n"),
                Mock(returncode=0, stdout="git@github.com:test/repo.git\n"),
                Mock(returncode=0, stdout="/tmp/test\n"),
            ]
            controller.initialise(
                workspace_root=workspace_root,
                verdict_log=VerdictLogConfig(enabled=False),
                chain=chain,
            )
        return controller

    @staticmethod
    def _bash_event(command: str) -> HookEvent:
        from claude_code_hooks_daemon.core.event import HookInput

        return HookEvent(
            event_type=EventType.PRE_TOOL_USE,
            hook_input=HookInput(
                tool_name="Bash",
                tool_input={"command": command},
                transcript_path="/tmp/transcript.jsonl",
                session_id="saturation-session",
            ),
        )

    @staticmethod
    def _restart_command() -> str:
        """This install's exact restart command, with its launcher on disk."""
        from claude_code_hooks_daemon.utils import cli_command

        launcher = cli_command.daemon_bin_path()
        launcher.parent.mkdir(parents=True, exist_ok=True)
        launcher.write_text("#!/bin/bash\n")
        command = cli_command.recovery_command("restart")
        assert command is not None
        return command

    def test_the_configured_capacity_sizes_the_shared_dispatcher(
        self, workspace_root: Path
    ) -> None:
        self._initialised_controller(
            workspace_root, ChainConfig(max_inflight=3, slot_wait_seconds=0.25)
        )
        dispatcher = get_default_dispatcher()
        assert dispatcher.max_inflight == 3
        assert dispatcher.slot_wait_seconds == 0.25

    def test_only_the_exact_recovery_command_is_routed_capacity_exempt(
        self, workspace_root: Path
    ) -> None:
        from claude_code_hooks_daemon.core.hook_result import HookResult
        from claude_code_hooks_daemon.core.router import EventRouter

        controller = self._initialised_controller(workspace_root, ChainConfig())
        restart = self._restart_command()
        captured: list[bool] = []

        def fake_route(
            self: EventRouter,
            event_type: EventType,
            hook_input: dict[str, Any],
            strict_mode: bool = False,
            *,
            collect_all: bool = False,
            deadline_seconds: float | None = None,
            max_safety_input_bytes: int | None = None,
            arrival_time: float | None = None,
            capacity_exempt: bool = False,
        ) -> ChainExecutionResult:
            captured.append(capacity_exempt)
            return ChainExecutionResult(result=HookResult.allow())

        with patch.object(EventRouter, "route", new=fake_route):
            controller.process_event(self._bash_event(restart))
            controller.process_event(self._bash_event(f"{restart} && echo hi"))
            controller.process_event(self._bash_event("echo hi"))

        assert captured == [True, False, False]

    def test_a_full_pool_denies_other_calls_but_judges_the_recovery_command(
        self, workspace_root: Path
    ) -> None:
        controller = self._initialised_controller(
            workspace_root, ChainConfig(max_inflight=1, slot_wait_seconds=0.0)
        )
        restart = self._restart_command()
        dispatcher = get_default_dispatcher()
        occupied = threading.Event()
        release = threading.Event()

        def _hold() -> None:
            occupied.set()
            release.wait(timeout=DispatchTestTimeout.GENEROUS)

        holder = threading.Thread(
            target=dispatcher.run,
            args=(_hold,),
            kwargs={"timeout": DispatchTestTimeout.GENEROUS, "label": "holder"},
        )
        holder.start()
        try:
            assert occupied.wait(timeout=DispatchTestTimeout.NORMAL)
            ordinary = controller.process_event(self._bash_event("echo hi"))
            recovery = controller.process_event(self._bash_event(restart))
        finally:
            release.set()
            holder.join(timeout=DispatchTestTimeout.GENEROUS)

        assert ordinary.result.decision.value == "deny"
        # The wire form init.sh matches on (it keeps a verbatim copy).
        wire = ordinary.result.to_json("PreToolUse")["hookSpecificOutput"]
        assert wire["permissionDecisionReason"].startswith(DISPATCH_SATURATED_REASON)
        assert recovery.result.decision.value != "deny", recovery.result.reason


class TestControllerHealthStragglers:
    """Plan 00466 N40 M2: get_health() surfaces the shared dispatcher's
    straggler state, so a stuck-handler pileup is visible in `status`
    (and `bin/hooks-daemon status`) BEFORE it denies every PreToolUse call
    outright, per ``daemon.chain.straggler_unhealthy_count``.
    """

    def teardown_method(self) -> None:
        ProjectContext.reset()
        reset_default_dispatcher_for_tests()

    @pytest.fixture
    def workspace_root(self, tmp_path: Path) -> Path:
        workspace = tmp_path / "test-workspace"
        claude_dir = workspace / ".claude"
        claude_dir.mkdir(parents=True)
        (claude_dir / "hooks-daemon.yaml").write_text(
            "version: '1.0'\n"
            "daemon:\n"
            "  idle_timeout_seconds: 600\n"
            "  log_level: INFO\n"
            "handlers:\n"
            "  pre_tool_use: {}\n"
        )
        return workspace

    def _initialised_controller(
        self, workspace_root: Path, chain: ChainConfig | None = None
    ) -> DaemonController:
        controller = DaemonController()
        with patch("subprocess.run") as mock_run:
            mock_run.side_effect = [
                Mock(returncode=0, stdout="/tmp/test\n"),
                Mock(returncode=0, stdout="git@github.com:test/repo.git\n"),
                Mock(returncode=0, stdout="/tmp/test\n"),
            ]
            controller.initialise(
                workspace_root=workspace_root,
                verdict_log=VerdictLogConfig(enabled=False),
                chain=chain,
            )
        return controller

    @staticmethod
    def _make_stragglers(count: int) -> threading.Event:
        """Dispatch ``count`` calls that time out immediately and are still
        running when this returns. Caller must ``.set()`` the returned event
        to let them finish (and MUST, or they leak into later tests)."""
        release = threading.Event()
        dispatcher = get_default_dispatcher()
        for i in range(count):
            outcome = dispatcher.run(
                lambda: release.wait(timeout=DispatchTestTimeout.GENEROUS),
                timeout=DispatchTestTimeout.INSTANT,
                label=f"stuck-{i}",
            )
            assert isinstance(outcome, DispatchTimeout)
        time.sleep(0.03)  # let each straggler actually register itself
        return release

    def test_no_stragglers_reports_healthy_with_zero_counts(self) -> None:
        controller = DaemonController()

        health = controller.get_health()

        assert health["status"] == "healthy"
        assert health["stragglers"] == {
            "count": 0,
            "oldest_age_seconds": 0.0,
            "restart_after_seconds": Timeout.STRAGGLER_RESTART_AFTER_SECONDS,
            "at_capacity": False,
        }

    def test_stragglers_below_the_default_threshold_stay_healthy(self) -> None:
        controller = DaemonController()
        release = self._make_stragglers(1)  # default threshold is 4

        try:
            health = controller.get_health()
        finally:
            release.set()

        assert health["status"] == "healthy"
        assert health["stragglers"]["count"] == 1
        assert health["stragglers"]["oldest_age_seconds"] > 0.0

    def test_reaching_the_configured_threshold_reports_degraded(self, workspace_root: Path) -> None:
        controller = self._initialised_controller(
            workspace_root, chain=ChainConfig(straggler_unhealthy_count=2)
        )
        release = self._make_stragglers(2)

        try:
            health = controller.get_health()
        finally:
            release.set()

        assert health["status"] == "degraded"
        assert health["stragglers"]["count"] == 2
        assert "stragglers" in health.get("degraded_reasons", [])

    def test_none_threshold_disables_straggler_driven_degraded_status(
        self, workspace_root: Path
    ) -> None:
        controller = self._initialised_controller(
            workspace_root, chain=ChainConfig(straggler_unhealthy_count=None)
        )
        release = self._make_stragglers(10)

        try:
            health = controller.get_health()
        finally:
            release.set()

        assert health["status"] == "healthy"
        assert health["stragglers"]["count"] == 10


class TestControllerHealthChainDeadlineProblems:
    """Plan 00466 N40 review 2 mA4: a chain deadline that cannot beat the
    client's timeout is reported in health, not rejected at load -- the
    daemon still starts, with every guard on, and says what to fix."""

    _PROBLEM = "daemon.chain.deadline_seconds (20s) is not below transport.timeout_seconds"

    def teardown_method(self) -> None:
        ProjectContext.reset()

    @pytest.fixture
    def workspace_root(self, tmp_path: Path) -> Path:
        claude_dir = tmp_path / "test-workspace" / ".claude"
        claude_dir.mkdir(parents=True)
        (claude_dir / "hooks-daemon.yaml").write_text(
            "version: '1.0'\n"
            "daemon:\n"
            "  idle_timeout_seconds: 600\n"
            "  log_level: INFO\n"
            "handlers:\n"
            "  pre_tool_use: {}\n"
        )
        return claude_dir.parent

    def _initialised(self, workspace_root: Path, problems: list[str] | None) -> DaemonController:
        controller = DaemonController()
        with patch("subprocess.run") as mock_run:
            mock_run.side_effect = [
                Mock(returncode=0, stdout="/tmp/test\n"),
                Mock(returncode=0, stdout="git@github.com:test/repo.git\n"),
                Mock(returncode=0, stdout="/tmp/test\n"),
            ]
            controller.initialise(
                workspace_root=workspace_root,
                verdict_log=VerdictLogConfig(enabled=False),
                chain_deadline_problems=problems,
            )
        return controller

    def test_a_reported_problem_degrades_health_and_is_named(self, workspace_root: Path) -> None:
        health = self._initialised(workspace_root, [self._PROBLEM]).get_health()

        assert health["status"] == "degraded"
        assert "chain_deadline" in health["degraded_reasons"]
        assert health["chain_deadline_problems"] == [self._PROBLEM]

    def test_no_problem_leaves_health_untouched(self, workspace_root: Path) -> None:
        health = self._initialised(workspace_root, None).get_health()

        assert health["status"] == "healthy"
        assert "chain_deadline_problems" not in health


class TestConfigProblemsReachSessionStart:
    """Plan 00466 round 3: a config value the daemon did not apply as written
    (``daemon.transport.timeout_seconds`` over its cap, run at the cap) was
    only a log line, which nobody reads. It reaches the SessionStart
    config-problem advisory and ``health``; it is not a degraded state."""

    _CONFIG_PROBLEM = "daemon.transport.timeout_seconds=90 is too long; using 45."

    def teardown_method(self) -> None:
        ProjectContext.reset()

    @pytest.fixture
    def workspace_root(self, tmp_path: Path) -> Path:
        claude_dir = tmp_path / "test-workspace" / ".claude"
        claude_dir.mkdir(parents=True)
        (claude_dir / "hooks-daemon.yaml").write_text(
            "version: '1.0'\n"
            "daemon:\n"
            "  idle_timeout_seconds: 600\n"
            "  log_level: INFO\n"
            "handlers:\n"
            "  pre_tool_use: {}\n"
        )
        return claude_dir.parent

    def _with_config_problems(
        self, workspace_root: Path, problems: list[str] | None
    ) -> DaemonController:
        controller = DaemonController()
        with patch("subprocess.run") as mock_run:
            mock_run.side_effect = [
                Mock(returncode=0, stdout="/tmp/test\n"),
                Mock(returncode=0, stdout="git@github.com:test/repo.git\n"),
                Mock(returncode=0, stdout="/tmp/test\n"),
            ]
            controller.initialise(
                workspace_root=workspace_root,
                verdict_log=VerdictLogConfig(enabled=False),
                config_problems=problems,
            )
        return controller

    @staticmethod
    def _checker(controller: DaemonController) -> ProjectHandlerLoadCheckerHandler:
        for handler in controller.get_router().get_chain(EventType.SESSION_START).handlers:
            if isinstance(handler, ProjectHandlerLoadCheckerHandler):
                return handler
        raise AssertionError("ProjectHandlerLoadCheckerHandler was not registered")

    def test_the_advisory_names_the_problem(self, workspace_root: Path) -> None:
        controller = self._with_config_problems(workspace_root, [self._CONFIG_PROBLEM])
        checker = self._checker(controller)
        with patch.object(checker, "_read_state", return_value=ProjectHandlerHealthState()):
            assert checker.matches({}) is True
            text = "\n".join(checker.handle({}).context)
        assert self._CONFIG_PROBLEM in text

    def test_health_names_it_without_degrading(self, workspace_root: Path) -> None:
        health = self._with_config_problems(workspace_root, [self._CONFIG_PROBLEM]).get_health()
        assert health["config_problems"] == [self._CONFIG_PROBLEM]
        assert health["status"] == "healthy"

    def test_none_leaves_the_advisory_silent(self, workspace_root: Path) -> None:
        controller = self._with_config_problems(workspace_root, None)
        checker = self._checker(controller)
        with patch.object(checker, "_read_state", return_value=ProjectHandlerHealthState()):
            assert checker.matches({}) is False
        assert "config_problems" not in controller.get_health()


class TestProcessEventFailsClosedForPreToolUse:
    """Plan 00466 n24 security review, B1: an unexpected exception ANYWHERE
    in ``process_event`` (not only inside the handler chain, which already
    fails closed on its own -- Plan 00466 N24/N34) must not reach the
    controller's original catch-all, which was fail-OPEN
    (``HookResult.error()``, documented "Returns allow decision"). For
    PreToolUse this is now ``HookResult.error_deny()`` instead; every other
    event type is unaffected (a review-scoped fix, not a blanket change).
    """

    def teardown_method(self) -> None:
        ProjectContext.reset()
        reset_data_layer()

    @pytest.fixture
    def workspace_root(self, tmp_path: Path) -> Path:
        workspace = tmp_path / "test-workspace"
        claude_dir = workspace / ".claude"
        claude_dir.mkdir(parents=True)
        (claude_dir / "hooks-daemon.yaml").write_text(
            "version: '1.0'\n"
            "daemon:\n"
            "  idle_timeout_seconds: 600\n"
            "  log_level: INFO\n"
            "handlers:\n"
            "  pre_tool_use: {}\n"
        )
        return workspace

    def _initialised_controller(self, workspace_root: Path) -> DaemonController:
        controller = DaemonController()
        with patch("subprocess.run") as mock_run:
            mock_run.side_effect = [
                Mock(returncode=0, stdout="/tmp/test\n"),
                Mock(returncode=0, stdout="git@github.com:test/repo.git\n"),
                Mock(returncode=0, stdout="/tmp/test\n"),
            ]
            controller.initialise(
                workspace_root=workspace_root,
                verdict_log=VerdictLogConfig(enabled=False),
            )
        return controller

    @staticmethod
    def _bash_event(command: str = "echo hi") -> HookEvent:
        from claude_code_hooks_daemon.core.event import HookInput

        return HookEvent(
            event_type=EventType.PRE_TOOL_USE,
            hook_input=HookInput(
                tool_name="Bash",
                tool_input={"command": command},
                session_id="fail-closed-session",
            ),
        )

    @staticmethod
    def _session_start_event() -> HookEvent:
        from claude_code_hooks_daemon.core.event import HookInput

        return HookEvent(
            event_type=EventType.SESSION_START,
            hook_input=HookInput(
                session_id="fail-closed-session",
            ),
        )

    def test_an_exception_anywhere_in_process_event_denies_pretooluse(
        self, workspace_root: Path
    ) -> None:
        from claude_code_hooks_daemon.core.router import EventRouter

        controller = self._initialised_controller(workspace_root)

        with patch.object(EventRouter, "route", side_effect=RuntimeError("boom")):
            result = controller.process_event(self._bash_event())

        assert result.result.decision.value == "deny"
        assert result.result.reason is not None
        assert "boom" in result.result.reason or "RuntimeError" in result.result.reason
        full_text = result.result.reason + "\n" + "\n".join(result.result.context)
        assert "hooks-daemon" in full_text.lower()

    def test_a_non_pretooluse_event_type_still_fails_open(self, workspace_root: Path) -> None:
        """Scope check: this fix is PreToolUse-specific, per the review's own
        direction -- a blanket fail-closed on every event type was not asked
        for and is not applied.
        """
        from claude_code_hooks_daemon.core.router import EventRouter

        controller = self._initialised_controller(workspace_root)

        with patch.object(EventRouter, "route", side_effect=RuntimeError("boom")):
            result = controller.process_event(self._session_start_event())

        assert result.result.decision.value == "allow"

    def test_an_invalid_request_shaped_as_pretooluse_denies(self, workspace_root: Path) -> None:
        """The EARLIER catch-all in ``process_request`` (a request that
        fails ``HookEvent.model_validate`` entirely) is also PreToolUse-
        scoped, best-effort from the raw request dict's own "event" field.
        """
        controller = self._initialised_controller(workspace_root)

        response = controller.process_request({"event": "PreToolUse", "hook_input": "not-a-dict"})

        # This early-exit path (request failed HookEvent.model_validate, so
        # there is no validated event to call to_json() with) uses
        # to_response_dict()'s PRD 3.2.2 shape, not to_json()'s
        # hookSpecificOutput wrapper -- pre-existing, unrelated to this fix.
        assert response["result"]["decision"] == "deny"

    def test_an_invalid_request_shaped_as_something_else_still_fails_open(
        self, workspace_root: Path
    ) -> None:
        controller = self._initialised_controller(workspace_root)

        response = controller.process_request({"event": "SessionStart", "hook_input": "not-a-dict"})

        assert response["result"]["decision"] != "deny"


class TestGlobalController:
    """Tests for global controller functions."""

    def teardown_method(self) -> None:
        """Reset controller after each test."""
        reset_controller()

    def test_get_controller_creates_instance(self) -> None:
        """get_controller creates a controller instance."""
        controller = get_controller()

        assert isinstance(controller, DaemonController)

    def test_get_controller_returns_same_instance(self) -> None:
        """get_controller returns the same instance."""
        controller1 = get_controller()
        controller2 = get_controller()

        assert controller1 is controller2

    def test_reset_controller(self) -> None:
        """reset_controller clears the global controller."""
        controller1 = get_controller()
        assert controller1 is not None

        reset_controller()

        controller2 = get_controller()
        assert controller2 is not controller1


class TestIntegration:
    """Integration tests for DaemonController."""

    def teardown_method(self) -> None:
        """Reset ProjectContext after each test."""
        ProjectContext.reset()

    @pytest.fixture
    def workspace_root(self, tmp_path: Path) -> Path:
        """Create a workspace root with config file for testing."""
        workspace = tmp_path / "test-workspace"
        claude_dir = workspace / ".claude"
        claude_dir.mkdir(parents=True)
        config_file = claude_dir / "hooks-daemon.yaml"
        config_file.write_text(
            "version: '1.0'\n"
            "daemon:\n"
            "  idle_timeout_seconds: 600\n"
            "  log_level: INFO\n"
            "handlers:\n"
            "  pre_tool_use: {}\n"
        )
        return workspace

    @pytest.fixture
    def controller(self) -> DaemonController:
        """Create a DaemonController instance."""
        return DaemonController()

    def test_full_request_processing_flow(
        self, controller: DaemonController, workspace_root: Path
    ) -> None:
        """Full flow from request to response."""
        # Initialize
        with patch("subprocess.run") as mock_run:
            mock_run.side_effect = [
                Mock(returncode=0, stdout="/tmp/test\n"),
                Mock(returncode=0, stdout="git@github.com:test/repo.git\n"),
                Mock(returncode=0, stdout="/tmp/test\n"),
            ]
            controller.initialise(workspace_root=workspace_root)

        # Process request
        request_data = {
            "event": "PreToolUse",
            "hook_input": {
                "tool_name": "Bash",
                "tool_input": {"command": "echo hello"},
                "transcript_path": "/tmp/transcript.jsonl",
            },
        }

        response = controller.process_request(request_data)

        # Verify response
        assert isinstance(response, dict)

        # Verify stats updated - should have processed 1 request
        stats = controller.get_stats()
        assert stats.requests_processed >= 1
        assert "PreToolUse" in stats.requests_by_event
        assert stats.errors == 0

    def test_multiple_requests(self, controller: DaemonController, workspace_root: Path) -> None:
        """Multiple requests accumulate stats."""
        with patch("subprocess.run") as mock_run:
            mock_run.side_effect = [
                Mock(returncode=0, stdout="/tmp/test\n"),
                Mock(returncode=0, stdout="git@github.com:test/repo.git\n"),
                Mock(returncode=0, stdout="/tmp/test\n"),
            ]
            controller.initialise(workspace_root=workspace_root)

        for i in range(5):
            request_data = {
                "event": "PreToolUse",
                "hook_input": {
                    "tool_name": "Bash",
                    "tool_input": {"command": f"echo {i}"},
                    "transcript_path": "/tmp/transcript.jsonl",
                },
            }
            controller.process_request(request_data)

        stats = controller.get_stats()
        assert stats.requests_processed >= 5
        assert stats.requests_by_event.get("PreToolUse", 0) >= 5

    def test_health_check_after_requests(
        self, controller: DaemonController, workspace_root: Path
    ) -> None:
        """Health check reflects request processing."""
        with patch("subprocess.run") as mock_run:
            mock_run.side_effect = [
                Mock(returncode=0, stdout="/tmp/test\n"),
                Mock(returncode=0, stdout="git@github.com:test/repo.git\n"),
                Mock(returncode=0, stdout="/tmp/test\n"),
            ]
            controller.initialise(workspace_root=workspace_root)

        request_data = {
            "event": "PreToolUse",
            "hook_input": {
                "tool_name": "Bash",
                "tool_input": {"command": "ls"},
                "transcript_path": "/tmp/transcript.jsonl",
            },
        }

        controller.process_request(request_data)

        health = controller.get_health()
        assert health["status"] == "healthy"
        assert health["initialised"] is True
        assert health["stats"]["requests_processed"] >= 1


class TestControllerVerdictLog:
    """Tests for verdict log wiring in process_event (Plan 00209).

    The verdict log is a core dispatch-level capability, not a per-handler
    opt-in — process_event() is the single choke point (mirrors the
    pre-existing data_layer.history.record() loop it sits alongside), reading
    VerdictLogConfig via initialise()'s narrow config-slice parameter (the
    same DI idiom already used for plan_workflow/pseudo_events_config, since
    the DaemonController(config=...) constructor parameter is not populated
    by the real daemon startup path).
    """

    def teardown_method(self) -> None:
        ProjectContext.reset()

    @pytest.fixture
    def workspace_root(self, tmp_path: Path) -> Path:
        workspace = tmp_path / "test-workspace"
        claude_dir = workspace / ".claude"
        claude_dir.mkdir(parents=True)
        config_file = claude_dir / "hooks-daemon.yaml"
        config_file.write_text(
            "version: '1.0'\n"
            "daemon:\n"
            "  idle_timeout_seconds: 600\n"
            "  log_level: INFO\n"
            "handlers:\n"
            "  pre_tool_use: {}\n"
        )
        return workspace

    def _initialised_controller(
        self, workspace_root: Path, verdict_log: VerdictLogConfig | None = None
    ) -> DaemonController:
        controller = DaemonController()
        with patch("subprocess.run") as mock_run:
            mock_run.side_effect = [
                Mock(returncode=0, stdout="/tmp/test\n"),
                Mock(returncode=0, stdout="git@github.com:test/repo.git\n"),
                Mock(returncode=0, stdout="/tmp/test\n"),
            ]
            controller.initialise(workspace_root=workspace_root, verdict_log=verdict_log)
        return controller

    def _bash_event(self, command: str = "git push --force origin main") -> "HookEvent":
        from claude_code_hooks_daemon.core.event import HookInput

        return HookEvent(
            event_type=EventType.PRE_TOOL_USE,
            hook_input=HookInput(
                tool_name="Bash",
                tool_input={"command": command},
                transcript_path="/tmp/transcript.jsonl",
                session_id="verdict-test-session",
            ),
        )

    def _verdict_log_path(self, workspace_root: Path) -> Path:
        return (
            workspace_root
            / ".claude"
            / "hooks-daemon"
            / "untracked"
            / "logs"
            / "hooks"
            / "verdicts.jsonl"
        )

    def test_default_enabled_writes_verdicts_jsonl(self, workspace_root: Path) -> None:
        """Default (no verdict_log passed) is enabled — metadata-only, no
        privacy reason to ship dormant (Task 2.6)."""
        controller = self._initialised_controller(workspace_root)

        controller.process_event(self._bash_event())

        assert self._verdict_log_path(workspace_root).exists()

    def test_disabled_writes_nothing(self, workspace_root: Path) -> None:
        controller = self._initialised_controller(
            workspace_root, verdict_log=VerdictLogConfig(enabled=False)
        )

        controller.process_event(self._bash_event())

        assert not self._verdict_log_path(workspace_root).exists()

    def test_recorded_line_carries_session_and_event(self, workspace_root: Path) -> None:
        import json

        controller = self._initialised_controller(workspace_root)

        controller.process_event(self._bash_event())

        lines = self._verdict_log_path(workspace_root).read_text(encoding="utf-8").splitlines()
        assert lines
        record = json.loads(lines[0])
        assert record["session"] == "verdict-test-session"
        assert record["event"] == "PreToolUse"
        assert record["tool"] == "Bash"

    def test_escape_hatch_is_recorded_even_with_no_matched_handler(
        self, workspace_root: Path
    ) -> None:
        """An escape-hatch marker on an otherwise-unremarkable command still
        yields a synthetic override line end to end through process_event."""
        import json

        controller = self._initialised_controller(workspace_root)

        controller.process_event(
            self._bash_event(command='MUST_STASH_BECAUSE="urgent fix"; git stash')
        )

        lines = self._verdict_log_path(workspace_root).read_text(encoding="utf-8").splitlines()
        records = [json.loads(line) for line in lines]
        assert any(r["overridden"] for r in records)
