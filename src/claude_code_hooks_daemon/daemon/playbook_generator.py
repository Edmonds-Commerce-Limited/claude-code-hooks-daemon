"""Playbook generator for acceptance testing.

This module generates acceptance test playbooks from handler definitions.
Handlers implement get_acceptance_tests() which returns AcceptanceTest objects.
This generator collects all tests and formats them as a markdown playbook
or structured JSON for automated test execution.
"""

from __future__ import annotations

import json
import logging
import shutil
from collections.abc import Sequence
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Any

from claude_code_hooks_daemon.config.models import handler_options
from claude_code_hooks_daemon.constants.config import resolve_priority
from claude_code_hooks_daemon.core import AcceptanceTest
from claude_code_hooks_daemon.core.cli_acceptance_test import CliAcceptanceTest
from claude_code_hooks_daemon.handlers.registry import (
    EVENT_TYPE_MAPPING,
    apply_handler_options,
    event_dir_name_matches_module,
)
from claude_code_hooks_daemon.pseudo_events.registry import (
    enabled_pseudo_event_handler_classes,
)
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.npm import has_llm_commands_in_package_json

if TYPE_CHECKING:
    from claude_code_hooks_daemon.handlers.registry import HandlerRegistry

logger = logging.getLogger(__name__)


# Type alias for collected test data tuple:
# (handler_name, event_type_str, priority, tests, source)
CollectedTests = list[tuple[str, str, int, list[AcceptanceTest], str]]

# A pseudo-event handler has no EventType, so its "event" column names the
# pseudo-event that drives it. Prefixed so a reader can tell at a glance that
# the trigger is a ratio on real events, not a hook event of its own.
PSEUDO_EVENT_LABEL_PREFIX = "pseudo:"
PSEUDO_EVENT_SOURCE = "pseudo-event"


def _apply_configured_options(instance: object, handler_config: Any) -> None:
    """Set a handler's configured options before asking what it declares.

    A handler whose behaviour is switched by an option declares DIFFERENT
    acceptance tests per option value — `ask_user_question_blocker` in
    `mode: unattended` denies the justified question every other mode allows.
    Instantiating it bare made the playbook describe the DEFAULT mode while the
    daemon ran the configured one.

    That is not a documentation nit, because the acceptance harness DISPATCHES
    these declarations against the live daemon, which does apply options. The
    two disagreed, and the harness reported it as the handler misbehaving.

    Uses the registry's own ``apply_handler_options``, so a handler reads its
    options the same way whoever built it. Option INHERITANCE
    (``shares_options_with``) is not reproduced here: it needs the registry's
    two-pass collection over every handler, and no handler currently both
    inherits options and varies its declared tests by one.
    """
    apply_handler_options(instance, handler_options(handler_config))


def _event_type_label(handler: object, default: str) -> str:
    """Name the event a plugin/project handler is registered for.

    A handler normally carries an ``EventType`` enum; a plain string is passed
    through and a handler with no ``event_type`` at all gets ``default``.
    """
    event_type: object = getattr(handler, "event_type", default)
    if isinstance(event_type, Enum):
        return str(event_type.value)
    return str(event_type)


#: Events whose injected context Claude Code surfaces as a system-reminder in
#: the transcript, so a human tester can SEE a context test pass. This is an
#: intentional narrow subset of the wired-event catalogue, not a stale copy of
#: it: on every other event the context is consumed silently, so the playbook
#: marks those tests VERIFIED_BY_LOAD rather than asking the tester to look.
_OBSERVABLE_CONTEXT_EVENTS = frozenset({"SessionStart", "UserPromptSubmit", "PostToolUse"})

#: The minimal payload a probe needs to stand for each event, for the events a
#: bare payload can drive (GitHub #1000). PostToolUse needs a real tool call, so it
#: is absent and its context tests get no direct check.
_DIRECT_PROBE_PAYLOADS: dict[str, dict[str, str]] = {
    "SessionStart": {"source": "startup"},
    "UserPromptSubmit": {"prompt": "acceptance direct check"},
}


def direct_probe_command(
    handler_class_name: str, event_type: str, test: AcceptanceTest
) -> str | None:
    """The ``probe --only`` command that runs a context test's handler alone, or None.

    The session's own chain can stop at its dispatch budget and drop the output
    of every handler that had not finished (GitHub #1000), so an OBSERVABLE test
    may have nothing to observe. This command runs the one handler, outside that
    chain. ``--only`` takes the config key, so it is derived from the class name.
    """
    payload = _DIRECT_PROBE_PAYLOADS.get(event_type)
    if test.test_type.value != "context" or payload is None:
        return None
    from claude_code_hooks_daemon.handlers.registry import handler_config_key

    return daemon_cli_command(
        "probe",
        event_type,
        "--json",
        f"'{json.dumps(payload)}'",
        "--only",
        handler_config_key(handler_class_name),
    )


def _direct_probe_block(
    handler_class_name: str, event_type: str, test: AcceptanceTest
) -> list[str]:
    """The markdown for a test's direct check, or nothing when it has none."""
    command = direct_probe_command(handler_class_name, event_type, test)
    if command is None:
        return []
    return [
        "**Direct check** (when the session-start notice says this handler did not finish):",
        "```bash",
        command,
        "```",
        "PASS when it prints `probe_only:` naming this handler and any expected pattern "
        "matches its response. An empty response is a pass for a handler that found "
        "nothing to report.",
        "",
    ]


def _tool_payload_block(test: AcceptanceTest) -> list[str]:
    """Render the declared tool call for a test whose command is prose.

    Returns an empty list for the ordinary case (a literal shell command, no
    payload). Shared by the built-in and project-handler renderers so a
    payload is never shown in one section and hidden in the other.

    Rendered ALONGSIDE the prose ``command``, never instead of it: the payload
    is what a harness dispatches, the sentence is what a human tester follows.
    Showing only the payload would fix a machine and break a person; showing
    only the prose is the state that produced the guessing this replaces.
    """
    if test.tool_payload is None:
        return []
    return [
        f"**Tool call** (dispatch this, not the prose above): `{test.tool_payload.tool_name}`",
        "```json",
        json.dumps(test.tool_payload.tool_input, indent=2, sort_keys=True),
        "```",
        "",
    ]


def _skip_block(test: AcceptanceTest) -> list[str]:
    """Render the SKIP block for a test that must not be executed.

    Returns an empty list when the test should be run normally. Built-in and
    project handlers share this so a test is never skipped in one section and
    demanded in the other.

    Three reasons a test is unrunnable, in precedence order:

    1. ``harness_cannot_produce`` — Claude Code rewrites the input before the
       daemon sees it, so the assertion is unreachable by construction. Checked
       first: no tool install can make such a test runnable.
    2. ``required_tools`` — a language toolchain is absent from this machine,
       so the test is merely unrunnable *here*.
    3. ``requires_llm_commands`` — the project's ``package.json`` declares no
       ``llm:``-prefixed script, so the handler takes its advisory branch
       instead of exercising the real tool this test means to validate.
    """
    if test.harness_cannot_produce:
        return [
            "**⚠️ SKIP**: Claude Code cannot produce the input this test needs.",
            f"*{test.harness_cannot_produce}*",
            "",
            "**Result**: SKIP (unreachable through the harness — verified by unit tests)",
        ]

    if test.required_tools:
        missing = [t for t in test.required_tools if not shutil.which(t)]
        if missing:
            missing_str = ", ".join(f"`{t}`" for t in missing)
            return [
                f"**⚠️ SKIP**: Required tool(s) not installed: {missing_str}",
                f"*Install {', '.join(missing)} to enable this test.*",
                "",
                "**Result**: SKIP (tool not available)",
            ]

    if test.requires_llm_commands and not has_llm_commands_in_package_json(Path.cwd()):
        return [
            "**⚠️ SKIP**: No `llm:`-prefixed script declared in `package.json`.",
            "*Add an `llm:` script (see the handler's CLAUDE.md guidance) to "
            "enable this test, or accept that it only exercises the advisory "
            "branch here.*",
            "",
            "**Result**: SKIP (llm: commands not available)",
        ]

    return []


def find_deny_capable_handlers_without_allow_case(
    tests: Sequence[dict[str, Any]],
) -> list[str]:
    """Handler keys that declare a DENY acceptance test but no ALLOW one.

    Plan 00200 Task 6.4. Six false positives (EnforceLlmQaHandler,
    destructive_git, pipe_blocker, lsp_enforcement, plan_qa_commit_gate,
    plan_number_helper) traced to one structural gap: a handler's
    ``get_acceptance_tests()`` declares what it blocks and nothing declares
    what it must NOT block. A positive-only acceptance-test suite cannot
    catch over-broad matching by construction — the fix is a requirement,
    not six one-off patches.

    A handler is "DENY-capable" when any of its OWN declared acceptance
    tests expects ``deny``. Such a handler must ALSO declare at least one
    test expecting ``allow`` — a realistic, near-miss command that is
    superficially similar to what it blocks but is legitimate. A handler
    that never declares a DENY test (purely advisory/context handlers) has
    nothing to prove here and is never flagged.

    Consumes the same dict shape :meth:`PlaybookGenerator.generate_json`
    already produces (``source``, ``event_type``, ``handler_name``,
    ``expected_decision``), so it sees library, plugin, and project
    handlers uniformly with zero extra plumbing. CLI-feature entries (no
    ``handler_name`` key) are not handlers and are skipped.

    Args:
        tests: Acceptance-test dicts, e.g. from ``generate_json()``.

    Returns:
        Sorted ``"source:event_type/handler_name"`` keys missing the case.
    """
    decisions_by_handler: dict[str, set[str]] = {}
    for entry in tests:
        handler_name = entry.get("handler_name")
        if handler_name is None:
            continue
        key = f"{entry['source']}:{entry['event_type']}/{handler_name}"
        decisions_by_handler.setdefault(key, set()).add(entry["expected_decision"])

    return sorted(
        key
        for key, decisions in decisions_by_handler.items()
        if "deny" in decisions and "allow" not in decisions
    )


class PlaybookGenerator:
    """Generate acceptance test playbooks from handler definitions."""

    __slots__ = (
        "_cli_acceptance_tests",
        "_config",
        "_plugins",
        "_project_handlers",
        "_pseudo_events",
        "_registry",
    )

    def __init__(
        self,
        config: dict[str, Any],
        registry: HandlerRegistry,
        plugins: list[Any] | None = None,
        project_handlers: list[Any] | None = None,
        cli_acceptance_tests: list[CliAcceptanceTest] | None = None,
        pseudo_events: dict[str, Any] | None = None,
    ) -> None:
        """Initialize playbook generator.

        Args:
            config: Configuration dictionary (handlers section from hooks-daemon.yaml)
            registry: Handler registry with discovered handlers
            plugins: Optional list of plugin handler instances to include in playbook
            project_handlers: Optional list of project handler instances to include in playbook
            cli_acceptance_tests: Optional list of CLI feature acceptance tests
            pseudo_events: Optional ``pseudo_events:`` config section. Pseudo-event
                handlers are not reachable through ``EVENT_TYPE_MAPPING`` (they have
                no event type and no ``handlers:`` entry), so without this they are
                omitted from the playbook entirely — which is what happened to both
                nitpick handlers until Plan 00237. A release acceptance gate cannot
                run tests it was never told about, and a generator that omits them
                reports nothing at all.
        """
        self._config = config
        self._registry = registry
        self._plugins = plugins or []
        self._project_handlers = project_handlers or []
        self._cli_acceptance_tests = cli_acceptance_tests or []
        self._pseudo_events = pseudo_events or {}

    def _collect_tests(
        self, include_disabled: bool = False
    ) -> tuple[CollectedTests, CollectedTests]:
        """Collect acceptance tests from all handler sources.

        Shared logic used by both generate_markdown() and generate_json().

        Args:
            include_disabled: Include tests from disabled handlers

        Returns:
            Tuple of (library_and_plugin_tests, project_handler_tests).
            Each is a list of (handler_name, event_type, priority, tests, source) tuples
            sorted by priority (lower = higher precedence).
        """
        tests_by_handler: CollectedTests = []

        # Iterate through all event types for registry handlers
        for event_dir_name, event_type in EVENT_TYPE_MAPPING.items():
            event_config = self._config.get(event_dir_name, {})

            for handler_class_name in self._registry.list_handlers():
                handler_class = self._registry.get_handler_class(handler_class_name)
                if not handler_class:
                    continue

                # Segment match, not substring (Plan 00311 follow-up, R2): a
                # raw `in` check on the dotted module path also matched
                # subagent_stop handlers under "stop" (and post_tool_use_
                # failure handlers under "post_tool_use"), duplicating their
                # acceptance tests across both sections. See
                # `event_dir_name_matches_module`'s docstring.
                if not event_dir_name_matches_module(event_dir_name, handler_class.__module__):
                    continue

                from claude_code_hooks_daemon.handlers.registry import (
                    config_skip_reason,
                    handler_config_key,
                )

                config_key = handler_config_key(handler_class_name)
                handler_config = event_config.get(config_key, {})

                # An absent block defers to the handler's declared default,
                # as `register_all` does (Plan 00483 N55).
                is_enabled = (
                    config_skip_reason(
                        handler_config,
                        registry_disabled=False,
                        default_enabled=handler_class.default_enabled,
                        present=config_key in event_config,
                    )
                    is None
                )

                if not is_enabled and not include_disabled:
                    logger.debug("Skipping disabled handler: %s", handler_class_name)
                    continue

                try:
                    instance = handler_class()
                    _apply_configured_options(instance, handler_config)

                    if hasattr(instance, "get_acceptance_tests"):
                        tests = instance.get_acceptance_tests()
                        if tests:
                            priority = resolve_priority(handler_config, instance.priority)
                            tests_by_handler.append(
                                (handler_class_name, event_type.value, priority, tests, "library")
                            )
                            logger.debug(
                                "Collected %d tests from %s", len(tests), handler_class_name
                            )
                except Exception as e:
                    log_and_continue(
                        logger,
                        e,
                        reason=f"a handler {handler_class_name} whose acceptance tests cannot be built is left out of the playbook; the other handlers' tests must still be generated",
                    )

        # Collect from pseudo-event handlers. Read through the shared registry
        # so a new pseudo-event reaches this generator, the docs generator and
        # the CLAUDE.md injector at once, rather than needing a fourth ad-hoc
        # block here (Plan 00237).
        for pseudo_name, entries in enabled_pseudo_event_handler_classes(
            self._pseudo_events
        ).items():
            for handler_class in entries.values():
                try:
                    instance = handler_class()
                    tests = instance.get_acceptance_tests()
                    if tests:
                        tests_by_handler.append(
                            (
                                instance.name,
                                f"{PSEUDO_EVENT_LABEL_PREFIX}{pseudo_name}",
                                instance.priority,
                                tests,
                                PSEUDO_EVENT_SOURCE,
                            )
                        )
                        logger.debug(
                            "Collected %d tests from pseudo-event handler %s",
                            len(tests),
                            handler_class.__name__,
                        )
                except Exception as e:
                    log_and_continue(
                        logger,
                        e,
                        reason=f"a pseudo-event handler {handler_class.__name__} whose acceptance tests cannot be built is left out of the playbook; the other handlers' tests must still be generated",
                    )

        # Collect from plugin handlers
        for plugin_handler in self._plugins:
            try:
                if hasattr(plugin_handler, "get_acceptance_tests"):
                    tests = plugin_handler.get_acceptance_tests()
                    if tests:
                        handler_name = plugin_handler.__class__.__name__
                        event_type_str = _event_type_label(plugin_handler, "Plugin")

                        tests_by_handler.append(
                            (handler_name, event_type_str, plugin_handler.priority, tests, "plugin")
                        )
                        logger.debug("Collected %d tests from plugin %s", len(tests), handler_name)
            except Exception as e:
                log_and_continue(
                    logger,
                    e,
                    reason=f"a plugin handler {plugin_handler.__class__.__name__} whose acceptance tests cannot be built is left out of the playbook; the other handlers' tests must still be generated",
                )

        # Collect from project handlers
        project_tests_by_handler: CollectedTests = []
        for project_handler in self._project_handlers:
            try:
                if hasattr(project_handler, "get_acceptance_tests"):
                    tests = project_handler.get_acceptance_tests()
                    if tests:
                        handler_name = project_handler.__class__.__name__
                        event_type_str = _event_type_label(project_handler, "Project")

                        project_tests_by_handler.append(
                            (
                                handler_name,
                                event_type_str,
                                project_handler.priority,
                                tests,
                                "project",
                            )
                        )
                        logger.debug(
                            "Collected %d tests from project handler %s",
                            len(tests),
                            handler_name,
                        )
            except Exception as e:
                log_and_continue(
                    logger,
                    e,
                    reason=f"a project handler {project_handler.__class__.__name__} whose acceptance tests cannot be built is left out of the playbook; the other handlers' tests must still be generated",
                )

        # Sort by priority (lower = higher precedence)
        tests_by_handler.sort(key=lambda x: x[2])
        project_tests_by_handler.sort(key=lambda x: x[2])

        return tests_by_handler, project_tests_by_handler

    def generate_markdown(self, include_disabled: bool = False) -> str:
        """Generate acceptance test playbook in markdown format.

        Args:
            include_disabled: Include tests from disabled handlers

        Returns:
            Complete playbook as markdown string
        """
        tests_by_handler, project_tests_by_handler = self._collect_tests(include_disabled)

        # Convert to old format (without source field) for _format_playbook compatibility
        old_format: list[tuple[str, str, int, list[AcceptanceTest]]] = [
            (name, evt, pri, tests) for name, evt, pri, tests, _src in tests_by_handler
        ]
        old_project: list[tuple[str, str, int, list[AcceptanceTest]]] = [
            (name, evt, pri, tests) for name, evt, pri, tests, _src in project_tests_by_handler
        ]

        return self._format_playbook(old_format, old_project)

    def generate_json(
        self,
        include_disabled: bool = False,
        filter_type: str | None = None,
        filter_handler: str | None = None,
    ) -> list[dict[str, Any]]:
        """Generate acceptance tests as structured JSON list.

        Each test is a dictionary with all fields needed for automated execution.

        Args:
            include_disabled: Include tests from disabled handlers
            filter_type: Filter by test type ("blocking", "advisory", "context")
            filter_handler: Filter by handler name substring (case-insensitive)

        Returns:
            List of test dictionaries with fields:
            - test_number: Sequential test number
            - handler_name: Handler class name
            - event_type: Event type string (e.g. "PreToolUse")
            - priority: Handler priority
            - source: Where handler came from ("library", "plugin", "project")
            - title: Test title
            - command: Command to execute
            - description: Test description
            - expected_decision: Expected decision string
            - expected_message_patterns: List of regex patterns
            - test_type: Test type ("blocking", "advisory", "context")
            - setup_commands: Optional list of setup commands
            - cleanup_commands: Optional list of cleanup commands
            - safety_notes: Optional safety notes
            - requires_event: Optional event type required
        """
        tests_by_handler, project_tests_by_handler = self._collect_tests(include_disabled)

        # Combine all tests
        all_handler_tests = tests_by_handler + project_tests_by_handler

        result: list[dict[str, Any]] = []
        test_number = 1

        for handler_name, event_type, priority, tests, source in all_handler_tests:
            for test in tests:
                # Apply filter_type
                if filter_type and test.test_type.value != filter_type:
                    continue

                # Apply filter_handler (case-insensitive substring match)
                if filter_handler and filter_handler.lower() not in handler_name.lower():
                    continue

                test_dict: dict[str, Any] = {
                    "test_number": test_number,
                    "handler_name": handler_name,
                    "event_type": event_type,
                    "priority": priority,
                    "source": source,
                    "title": test.title,
                    "command": test.command,
                    "description": test.description,
                    "expected_decision": test.expected_decision.value,
                    "expected_message_patterns": test.expected_message_patterns,
                    "test_type": test.test_type.value,
                    "setup_commands": test.setup_commands,
                    "cleanup_commands": test.cleanup_commands,
                    "safety_notes": test.safety_notes,
                    "requires_event": test.requires_event,
                    "required_tools": test.required_tools,
                    "tools_available": all(shutil.which(t) for t in (test.required_tools or [])),
                    "requires_llm_commands": test.requires_llm_commands,
                    "direct_probe": direct_probe_command(handler_name, event_type, test),
                    # Mirrors "tools_available" for the requires_llm_commands
                    # precondition -- True (vacuously) when the test never
                    # declared it, exactly like tools_available on an empty
                    # required_tools list.
                    "llm_commands_available": (
                        has_llm_commands_in_package_json(Path.cwd())
                        if test.requires_llm_commands
                        else True
                    ),
                    "recommended_model": (
                        test.recommended_model.value if test.recommended_model else None
                    ),
                    "requires_main_thread": test.requires_main_thread,
                    # The harness's only signal that a test must be SKIPPED rather
                    # than executed. The markdown renderer shows it as a SKIP block;
                    # without it here a harness runs the test and reports a false
                    # failure, which is how a harness gets switched off.
                    "harness_cannot_produce": test.harness_cannot_produce,
                    # The declared tool call, for a test whose `command` is an
                    # English sentence rather than a shell command (Plan 00243).
                    # Emitted as the hook event's own field names so a harness
                    # copies them into its probe instead of regexing the prose --
                    # which is where the prototype's 49 false failures came from.
                    "tool_payload": (
                        {
                            "tool_name": test.tool_payload.tool_name,
                            "tool_input": test.tool_payload.tool_input,
                        }
                        if test.tool_payload is not None
                        else None
                    ),
                    # The RAW hook-input dict for a test `tool_payload` cannot
                    # describe -- an event with no tool call at all (Plan
                    # 00319 Task 4.6). Emitted verbatim; unlike `tool_payload`
                    # there is no envelope to rebuild here.
                    "hook_input": test.hook_input,
                    # Extra top-level event keys merged ALONGSIDE `tool_payload`
                    # -- a declared precondition (e.g. `transcript_path`) the
                    # payload itself cannot carry.
                    "extra_hook_input": test.extra_hook_input,
                }
                result.append(test_dict)
                test_number += 1

        # CLI feature tests
        for cli_test in self._cli_acceptance_tests:
            cli_dict: dict[str, Any] = {
                "test_number": test_number,
                "title": cli_test.title,
                "command": cli_test.command,
                "description": cli_test.description,
                "expected_stdout_patterns": cli_test.expected_stdout_patterns,
                "expected_exit_code": cli_test.expected_exit_code,
                "source": "cli",
                "test_type": "cli",
                "setup_commands": cli_test.setup_commands,
                "cleanup_commands": cli_test.cleanup_commands,
                "safety_notes": cli_test.safety_notes,
                "requires_main_thread": cli_test.requires_main_thread,
            }
            result.append(cli_dict)
            test_number += 1

        return result

    def _format_playbook(
        self,
        tests_by_handler: list[tuple[str, str, int, list[AcceptanceTest]]],
        project_tests_by_handler: list[tuple[str, str, int, list[AcceptanceTest]]] | None = None,
    ) -> str:
        """Format tests as markdown playbook.

        Args:
            tests_by_handler: List of (handler_name, event_type, priority, tests)
            project_tests_by_handler: Optional list of project handler tests

        Returns:
            Formatted markdown playbook
        """
        lines: list[str] = []

        # Header
        lines.append("# Acceptance Testing Playbook")
        lines.append("")
        lines.append(f"**Version**: Generated {datetime.now().strftime('%Y-%m-%d')}")
        lines.append(
            "**Purpose**: Validate that all hooks daemon handlers work correctly in real Claude Code usage"
        )
        lines.append("")
        lines.append("---")
        lines.append("")

        # Prerequisites section
        lines.append("## Prerequisites")
        lines.append("")
        lines.append("Before starting:")
        lines.append("")
        lines.append("1. **Restart daemon to ensure latest code is loaded**:")
        lines.append("   ```bash")
        lines.append(f"   {daemon_cli_command('restart')}")
        lines.append("   ```")
        lines.append("   Should show: `Daemon started successfully`")
        lines.append("")
        lines.append("2. **Verify daemon is running**:")
        lines.append("   ```bash")
        lines.append(f"   {daemon_cli_command('status')}")
        lines.append("   ```")
        lines.append("   Should show: `Status: RUNNING`")
        lines.append("")
        lines.append("---")
        lines.append("")

        # Instructions section
        lines.append("## Test Categories")
        lines.append("")
        lines.append("Tests are organized into three categories based on how they're verified:")
        lines.append("")
        lines.append("### 1. EXECUTABLE Tests (Blocking + Advisory)")
        lines.append("- **Must be tested** by running commands in main thread")
        lines.append("- PreToolUse handlers that block or provide advisory context")
        lines.append("- Run command, verify expected behaviour (block or advisory message)")
        lines.append("")
        lines.append("### 2. OBSERVABLE Tests (Context - Visible)")
        lines.append("- **Quick check** in system-reminders during normal session")
        lines.append("- SessionStart, UserPromptSubmit, PostToolUse lifecycle handlers")
        lines.append("- Just verify messages visible in your current context")
        lines.append("- **Time**: 30 seconds (no commands needed)")
        lines.append("")
        lines.append("### 3. VERIFIED_BY_LOAD Tests (Context - Untriggerable)")
        lines.append("- **Skip these tests** - cannot be triggered on demand")
        lines.append(
            "- SessionEnd, PreCompact, Stop, SubagentStop, Status, Notification, PermissionRequest"
        )
        lines.append("- Verified by daemon loading successfully + unit tests passing")
        lines.append("- **Time**: 0 minutes (already verified by Prerequisites step)")
        lines.append("")
        lines.append("---")
        lines.append("")
        lines.append("## Execution Routing")
        lines.append("")
        lines.append("Each test specifies two fields that tell you HOW and WHERE to run it:")
        lines.append("")
        lines.append("### Recommended Model")
        lines.append("")
        lines.append("The `Recommended Model` field (haiku / sonnet / opus) tells you which")
        lines.append("Claude model to use when running this test:")
        lines.append("")
        lines.append("| Model | When to use |")
        lines.append("|-------|-------------|")
        lines.append(
            "| **haiku** | Simple blocking tests — run command, verify it was denied. Fast and cheap. |"
        )
        lines.append(
            "| **sonnet** | Advisory/context tests — need to verify system-reminder content or nuanced output. |"
        )
        lines.append("| **opus** | Complex judgment tests requiring high-quality reasoning. |")
        lines.append("")
        lines.append("If `Recommended Model` is absent, use your own judgment.")
        lines.append("")
        lines.append("### Requires Main Thread")
        lines.append("")
        lines.append(
            "The `Requires Main Thread` field (yes / no) tells you where the test must run:"
        )
        lines.append("")
        lines.append("| Value | Meaning |")
        lines.append("|-------|---------|")
        lines.append(
            "| **no** | Can run in a sub-agent. Safe to delegate to a parallel Haiku/Sonnet sub-agent. |"
        )
        lines.append(
            "| **yes** | Must run in THIS session (main thread). Do NOT delegate to a sub-agent. |"
        )
        lines.append("")
        lines.append("**Why `requires_main_thread: yes`?**")
        lines.append(
            "- SessionStart / UserPromptSubmit system-reminders are NOT visible to sub-agents."
        )
        lines.append(
            "- Lifecycle events (SessionEnd, PreCompact, Stop, etc.) cannot be triggered on demand."
        )
        lines.append(
            "- These tests must be verified by looking at THIS session's context directly."
        )
        lines.append("")
        lines.append("**Why `requires_main_thread: no`?**")
        lines.append("- Verified experimentally: sub-agents ARE blocked by PreToolUse hooks.")
        lines.append("- Sub-agents DO see PostToolUse system-reminders in their own context.")
        lines.append("- These tests can run safely in parallel sub-agents for speed.")
        lines.append("")
        lines.append(
            "**If `Requires Main Thread` is absent, treat it as `yes` — do NOT delegate.**"
        )
        lines.append("Absence means the test was never classified, not that it is safe to")
        lines.append("delegate. Two shapes reach this state, and neither is delegable by")
        lines.append("default: a test marked SKIP is not run at all, and a CLI-feature test")
        lines.append("may restart the daemon or change the active mode, which would disrupt")
        lines.append("every test running in parallel with it.")
        lines.append("")
        lines.append("### Efficient Execution Strategy")
        lines.append("")
        lines.append(
            "1. **Collect all tests where `Requires Main Thread: no`** → batch into parallel sub-agents"
        )
        lines.append("   - Group by `Recommended Model` to use the right model for each batch")
        lines.append("   - Haiku sub-agents for blocking tests (cheapest, fastest)")
        lines.append("   - Sonnet sub-agents for advisory tests")
        lines.append(
            "2. **Run tests where `Requires Main Thread: yes` sequentially** in this session"
        )
        lines.append(
            "   - These are typically OBSERVABLE context checks (just look at system-reminders)"
        )
        lines.append("   - Or VERIFIED_BY_LOAD (skip — already confirmed by daemon restart above)")
        lines.append("")
        lines.append("---")
        lines.append("")
        lines.append("## Instructions")
        lines.append("")
        lines.append("**For EXECUTABLE tests (Blocking/Advisory):**")
        lines.append("1. Check `Requires Main Thread` — if `no`, delegate to a sub-agent")
        lines.append("2. Execute the command (Bash, Write, Edit as specified)")
        lines.append("3. Verify the expected behaviour occurs (block message or advisory context)")
        lines.append("4. Mark the test as PASS or FAIL")
        lines.append("5. If any test fails, stop and fix the issue before continuing")
        lines.append("")
        lines.append(
            "**For OBSERVABLE tests (Context - SessionStart/UserPromptSubmit/PostToolUse):**"
        )
        lines.append("1. These require `Requires Main Thread: yes` — do NOT delegate")
        lines.append("2. Look at system-reminders in your current session")
        lines.append(
            "3. Verify you see the expected messages (e.g., 'SessionStart hook system active')"
        )
        lines.append("4. No commands needed - just verify messages visible")
        lines.append(
            "5. A message missing while the session's context carries a `did not finish:` "
            "notice naming the handler (`... (their output is dropped)`) is not a FAIL: the "
            "chain stopped at its dispatch budget before that handler answered. Run the "
            "test's **Direct check** instead and judge it by that."
        )
        lines.append("")
        lines.append("**For VERIFIED_BY_LOAD tests (Context - Untriggerable):**")
        lines.append("1. Skip these tests entirely")
        lines.append("2. Already verified by daemon loading successfully in Prerequisites")
        lines.append("")
        lines.append("---")
        lines.append("")

        # Tests section
        lines.append("## Tests")
        lines.append("")

        test_number = 1
        for handler_name, event_type, priority, tests in tests_by_handler:
            if not tests:
                continue

            # Handler header
            lines.append(f"### Handler: {handler_name}")
            lines.append("")
            lines.append(f"**Event Type**: {event_type}")
            lines.append(f"**Priority**: {priority}")
            lines.append("")

            for test in tests:
                # Test header
                lines.append(f"#### Test {test_number}: {test.title}")
                lines.append("")

                # Skip unrunnable tests (harness-unreachable, or missing tooling)
                skip_lines = _skip_block(test)
                if skip_lines:
                    lines.extend(skip_lines)
                    lines.append("")
                    lines.append("---")
                    lines.append("")
                    test_number += 1
                    continue

                # Test details with category annotation for Context tests
                test_type_str = test.test_type.value.title()
                if test.test_type.value == "context":
                    if event_type in _OBSERVABLE_CONTEXT_EVENTS:
                        test_type_str = f"{test_type_str} (OBSERVABLE - check system-reminders)"
                    else:
                        test_type_str = f"{test_type_str} (VERIFIED_BY_LOAD - skip test)"

                lines.append(f"**Type**: {test_type_str}")
                lines.append(f"**Expected Decision**: {test.expected_decision.value}")
                if test.recommended_model:
                    lines.append(f"**Recommended Model**: {test.recommended_model.value}")
                lines.append(
                    f"**Requires Main Thread**: {'yes' if test.requires_main_thread else 'no'}"
                )
                lines.append("")

                # Description
                lines.append(f"**Description**: {test.description}")
                lines.append("")

                # Setup commands (if any)
                if test.setup_commands:
                    lines.append("**Setup**:")
                    lines.append("```bash")
                    for cmd in test.setup_commands:
                        lines.append(cmd)
                    lines.append("```")
                    lines.append("")

                # Command
                lines.append("**Command**:")
                lines.append("```bash")
                lines.append(test.command)
                lines.append("```")
                lines.append("")
                lines.extend(_tool_payload_block(test))

                # Expected message patterns
                if test.expected_message_patterns:
                    lines.append("**Expected Message Patterns**:")
                    for pattern in test.expected_message_patterns:
                        lines.append(f"- `{pattern}`")
                    lines.append("")
                lines.extend(_direct_probe_block(handler_name, event_type, test))

                # Safety notes (if any)
                if test.safety_notes:
                    lines.append(f"**Safety**: {test.safety_notes}")
                    lines.append("")

                # Cleanup commands (if any)
                if test.cleanup_commands:
                    lines.append("**Cleanup**:")
                    lines.append("```bash")
                    for cmd in test.cleanup_commands:
                        lines.append(cmd)
                    lines.append("```")
                    lines.append("")

                # Test result checkbox
                lines.append("**Result**: [ ] PASS [ ] FAIL")
                lines.append("")
                lines.append("---")
                lines.append("")

                test_number += 1

        # Project Handlers section (if any)
        if project_tests_by_handler:
            lines.append("## Project Handlers")
            lines.append("")

            for handler_name, event_type, priority, tests in project_tests_by_handler:
                if not tests:
                    continue

                lines.append(f"### Handler: {handler_name}")
                lines.append("")
                lines.append(f"**Event Type**: {event_type}")
                lines.append(f"**Priority**: {priority}")
                lines.append("**Source**: Project handler")
                lines.append("")

                for test in tests:
                    lines.append(f"#### Test {test_number}: {test.title}")
                    lines.append("")

                    # Skip unrunnable tests (harness-unreachable, or missing tooling)
                    skip_lines = _skip_block(test)
                    if skip_lines:
                        lines.extend(skip_lines)
                        lines.append("")
                        lines.append("---")
                        lines.append("")
                        test_number += 1
                        continue

                    # Test details with category annotation for Context tests
                    test_type_str = test.test_type.value.title()
                    if test.test_type.value == "context":
                        if event_type in _OBSERVABLE_CONTEXT_EVENTS:
                            test_type_str = f"{test_type_str} (OBSERVABLE - check system-reminders)"
                        else:
                            test_type_str = f"{test_type_str} (VERIFIED_BY_LOAD - skip test)"

                    lines.append(f"**Type**: {test_type_str}")
                    lines.append(f"**Expected Decision**: {test.expected_decision.value}")
                    if test.recommended_model:
                        lines.append(f"**Recommended Model**: {test.recommended_model.value}")
                    lines.append(
                        f"**Requires Main Thread**: {'yes' if test.requires_main_thread else 'no'}"
                    )
                    lines.append("")
                    lines.append(f"**Description**: {test.description}")
                    lines.append("")

                    if test.setup_commands:
                        lines.append("**Setup**:")
                        lines.append("```bash")
                        for cmd in test.setup_commands:
                            lines.append(cmd)
                        lines.append("```")
                        lines.append("")

                    lines.append("**Command**:")
                    lines.append("```bash")
                    lines.append(test.command)
                    lines.append("```")
                    lines.append("")
                    lines.extend(_tool_payload_block(test))

                    if test.expected_message_patterns:
                        lines.append("**Expected Message Patterns**:")
                        for pattern in test.expected_message_patterns:
                            lines.append(f"- `{pattern}`")
                        lines.append("")

                    if test.safety_notes:
                        lines.append(f"**Safety**: {test.safety_notes}")
                        lines.append("")

                    if test.cleanup_commands:
                        lines.append("**Cleanup**:")
                        lines.append("```bash")
                        for cmd in test.cleanup_commands:
                            lines.append(cmd)
                        lines.append("```")
                        lines.append("")

                    lines.append("**Result**: [ ] PASS [ ] FAIL")
                    lines.append("")
                    lines.append("---")
                    lines.append("")

                    test_number += 1

        # CLI Feature Tests section (if any)
        if self._cli_acceptance_tests:
            lines.append("## CLI Feature Tests")
            lines.append("")
            lines.append(
                "These tests verify CLI command behaviour (not hook handlers). "
                "Execute each command and verify expected stdout output."
            )
            lines.append("")

            for cli_test in self._cli_acceptance_tests:
                lines.append(f"#### Test {test_number}: {cli_test.title}")
                lines.append("")
                lines.append("**Type**: CLI Feature")
                lines.append(f"**Expected Exit Code**: {cli_test.expected_exit_code}")
                lines.append(
                    f"**Requires Main Thread**: {'yes' if cli_test.requires_main_thread else 'no'}"
                )
                lines.append("")
                lines.append(f"**Description**: {cli_test.description}")
                lines.append("")

                if cli_test.setup_commands:
                    lines.append("**Setup**:")
                    lines.append("```bash")
                    for cmd in cli_test.setup_commands:
                        lines.append(cmd)
                    lines.append("```")
                    lines.append("")

                lines.append("**Command**:")
                lines.append("```bash")
                lines.append(cli_test.command)
                lines.append("```")
                lines.append("")

                if cli_test.expected_stdout_patterns:
                    lines.append("**Expected Stdout Patterns**:")
                    for pattern in cli_test.expected_stdout_patterns:
                        lines.append(f"- `{pattern}`")
                    lines.append("")

                if cli_test.safety_notes:
                    lines.append(f"**Safety**: {cli_test.safety_notes}")
                    lines.append("")

                if cli_test.cleanup_commands:
                    lines.append("**Cleanup**:")
                    lines.append("```bash")
                    for cmd in cli_test.cleanup_commands:
                        lines.append(cmd)
                    lines.append("```")
                    lines.append("")

                lines.append("**Result**: [ ] PASS [ ] FAIL")
                lines.append("")
                lines.append("---")
                lines.append("")

                test_number += 1

        # Total handler count including project handlers
        total_handler_count = len(tests_by_handler)
        if project_tests_by_handler:
            total_handler_count += len(project_tests_by_handler)

        # Summary section
        lines.append("## Summary")
        lines.append("")
        lines.append(f"**Total Tests**: {test_number - 1}")
        lines.append(f"**Total Handlers**: {total_handler_count}")
        lines.append("")
        lines.append("**Completion Criteria**:")
        lines.append("- [ ] All tests marked PASS")
        lines.append("- [ ] No test failures")
        lines.append("- [ ] Daemon remains running throughout testing")
        lines.append("")

        return "\n".join(lines)
