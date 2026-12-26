"""Integration test for dogfooding: Ensure project uses all its own handlers.

This test verifies that the hooks daemon project's own .claude/hooks-daemon.yaml
configuration has ALL production handlers enabled. This is critical for dogfooding -
the project should use all its own features.

CRITICAL: If this test fails, it means we're not dogfooding our own handlers!
Enable missing handlers in .claude/hooks-daemon.yaml.
"""

import importlib
import logging
import pkgutil
from pathlib import Path

import pytest
import yaml

from claude_code_hooks_daemon import handlers
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.core.router import EventRouter
from claude_code_hooks_daemon.handlers import registry as registry_module
from claude_code_hooks_daemon.handlers.registry import (
    EVENT_TYPE_MAPPING,
    HandlerRegistry,
    is_discoverable_handler,
)

_PROJECT_ROOT = Path(__file__).resolve().parents[2]


def discover_all_production_handlers() -> dict[str, list[str]]:
    """Discover all production handler classes.

    Returns:
        Dict mapping event_type to list of handler class names (e.g., "DestructiveGitHandler")
    """
    handlers_by_event: dict[str, list[str]] = {}

    event_dirs = [
        "pre_tool_use",
        "post_tool_use",
        "session_start",
        "session_end",
        "pre_compact",
        "user_prompt_submit",
        "permission_request",
        "notification",
        "stop",
        "subagent_stop",
        "status_line",
    ]

    for event_dir in event_dirs:
        handlers_by_event[event_dir] = []
        event_module = importlib.import_module(f"claude_code_hooks_daemon.handlers.{event_dir}")

        for _importer, modname, _ispkg in pkgutil.iter_modules(event_module.__path__):
            # Skip private modules
            if modname.startswith("_"):
                continue

            module = importlib.import_module(
                f"claude_code_hooks_daemon.handlers.{event_dir}.{modname}"
            )
            for attr_name in dir(module):
                attr = getattr(module, attr_name)
                # The production predicate, not a copy of it. This helper's
                # own copy filtered bases by NAME (`"Base" not in ...`),
                # which cannot work: a per-event alias shares the class
                # object, so `PreCompactHandlerBase` reports itself as
                # `AdvisoryHandler`. Abstractness is the real question.
                if is_discoverable_handler(attr):
                    handlers_by_event[event_dir].append(attr.__name__)

    return handlers_by_event


def load_project_config() -> dict:
    """Load the project's .claude/hooks-daemon.yaml configuration.

    Returns:
        Parsed YAML configuration dictionary
    """
    config_path = Path(__file__).parent.parent.parent / ".claude" / "hooks-daemon.yaml"
    with open(config_path) as f:
        return yaml.safe_load(f)


def class_name_to_snake_case(class_name: str) -> str:
    """Convert ClassName to snake_case config key.

    Examples:
        DestructiveGitHandler -> destructive_git
        SedBlockerHandler -> sed_blocker
        AutoApproveReadsHandler -> auto_approve_reads
    """
    # Remove Handler suffix if present
    if class_name.endswith("Handler"):
        class_name = class_name[:-7]  # Remove "Handler"

    # Convert PascalCase to snake_case
    import re

    s1 = re.sub("(.)([A-Z][a-z]+)", r"\1_\2", class_name)
    return re.sub("([a-z0-9])([A-Z])", r"\1_\2", s1).lower()


class TestDogfoodingConfiguration:
    """Test that this project dogfoods all its own handlers.

    DOGFOODING PRINCIPLE: ALL handlers discovered in the codebase MUST be
    enabled in .claude/hooks-daemon.yaml. No exceptions. This ensures:
    1. We use every feature we build
    2. Adding a new handler automatically requires enabling it
    3. We catch configuration drift immediately
    """

    def test_all_production_handlers_are_enabled(self):
        """DOGFOODING: All production handlers must be enabled in project config.

        This test dynamically discovers all handler classes and verifies each
        is enabled. If you add a new handler, this test will fail until you
        enable it in .claude/hooks-daemon.yaml.
        """
        # Discover all production handlers in the codebase
        discovered = discover_all_production_handlers()

        # Load project configuration
        config = load_project_config()
        handlers_config = config.get("handlers", {})

        # Opt-in handlers that are intentionally disabled by default.
        # These handlers change fundamental behavior and must be explicitly enabled.
        opt_in_handlers = frozenset(
            {
                "validate_instruction_content",  # False positives on this project's own CLAUDE.md/README.md
                # Opt-in transcript mining (Plan 00274); dogfood enablement is a
                # deliberate main-thread act after merge, not a default.
                "skill_opportunity_detector",
                # Ships disabled by default; a project opts in deliberately.
                "human_approval_check",
            }
        )

        # Track missing handlers
        missing_handlers: dict[str, list[str]] = {}

        for event_type, handler_classes in discovered.items():
            event_config = handlers_config.get(event_type, {})

            # Handle empty sections (e.g., "session_end: {}" becomes None)
            if event_config is None:
                event_config = {}

            for handler_class in handler_classes:
                # Convert handler class name to expected config key
                expected_config_key = class_name_to_snake_case(handler_class)

                # Skip opt-in handlers (intentionally disabled by default)
                if expected_config_key in opt_in_handlers:
                    continue

                # Check if handler exists in config and is enabled
                if expected_config_key in event_config:
                    handler_cfg = event_config[expected_config_key]
                    if not handler_cfg.get("enabled", False):
                        if event_type not in missing_handlers:
                            missing_handlers[event_type] = []
                        missing_handlers[event_type].append(
                            f"{handler_class} (config key: {expected_config_key}) is DISABLED"
                        )
                else:
                    # Handler exists in code but not in config
                    if event_type not in missing_handlers:
                        missing_handlers[event_type] = []
                    missing_handlers[event_type].append(
                        f"{handler_class} is NOT IN CONFIG (expected key: {expected_config_key})"
                    )

        # Assert all handlers are enabled
        if missing_handlers:
            error_msg = [
                "\n❌ DOGFOODING FAILURE: This project is not using all its own handlers!",
                "\nMissing or disabled handlers by event type:",
            ]
            for event_type, handlers in sorted(missing_handlers.items()):
                error_msg.append(f"\n{event_type}:")
                for handler in handlers:
                    error_msg.append(f"  - {handler}")

            error_msg.append(
                "\n\n🔧 ACTION REQUIRED: Enable these handlers in .claude/hooks-daemon.yaml"
            )
            error_msg.append(
                "This project MUST dogfood all its own features (except optional ones)."
            )

            pytest.fail("".join(error_msg))

    def test_strict_mode_is_enabled(self):
        """DOGFOODING: Strict mode must be enabled for FAIL FAST behavior."""
        config = load_project_config()

        daemon_config = config.get("daemon", {})
        input_validation = daemon_config.get("input_validation", {})

        assert input_validation.get("enabled", False) is True, (
            "Input validation must be enabled for dogfooding. "
            "Set daemon.input_validation.enabled: true"
        )

        assert daemon_config.get("strict_mode", False) is True, (
            "Daemon strict mode must be enabled for dogfooding (FAIL FAST on ALL errors). "
            "Set daemon.strict_mode: true"
        )

    def test_config_has_all_event_types(self):
        """Config must have sections for all supported event types."""
        config = load_project_config()
        handlers_config = config.get("handlers", {})

        expected_events = {
            "pre_tool_use",
            "post_tool_use",
            "session_start",
            "session_end",
            "pre_compact",
            "user_prompt_submit",
            "permission_request",
            "notification",
            "stop",
            "subagent_stop",
            "status_line",
        }

        config_events = set(handlers_config.keys())

        missing_events = expected_events - config_events
        assert not missing_events, (
            f"Config missing sections for event types: {missing_events}\n"
            "Add these sections to .claude/hooks-daemon.yaml"
        )


class TestEveryHandlerLoads:
    """The load check a worktree gets, where no daemon runs (GitHub #1030).

    The registry leaves a handler it cannot load out and goes on, so the daemon starts
    without it; here that is a failure.
    """

    def test_every_handler_module_imports(self) -> None:
        folders = [
            module.name for module in pkgutil.iter_modules(handlers.__path__) if module.ispkg
        ]
        events = sorted(set(folders) & set(EVENT_TYPE_MAPPING))
        assert "pre_tool_use" in events
        for event in events:
            package = importlib.import_module(f"{handlers.__name__}.{event}")
            for module in pkgutil.iter_modules(package.__path__):
                importlib.import_module(f"{package.__name__}.{module.name}")

    def test_every_handler_is_made_with_the_project_configuration(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        ProjectContext.reset()
        ProjectContext.initialize(_PROJECT_ROOT / ".claude" / "hooks-daemon.yaml")
        registry = HandlerRegistry()
        with caplog.at_level(logging.DEBUG, logger=registry_module.__name__):
            assert registry.register_all(EventRouter(), config=load_project_config()["handlers"])
        assert not registry.option_failures
        assert [
            record.getMessage()
            for record in caplog.records
            if "fails to instantiate" in record.getMessage()
        ] == []
