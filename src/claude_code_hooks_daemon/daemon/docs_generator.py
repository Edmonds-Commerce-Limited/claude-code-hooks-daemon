"""Documentation generator for hooks daemon configuration.

Generates .claude/HOOKS-DAEMON.md from live config and handler metadata.
This provides agents with an accurate, auto-generated summary of active
handlers, plan mode settings, and configuration reference.
"""

from __future__ import annotations

import inspect
import logging
from datetime import datetime
from typing import TYPE_CHECKING, Any

from claude_code_hooks_daemon.constants.config import resolve_priority
from claude_code_hooks_daemon.handlers.registry import (
    EVENT_TYPE_MAPPING,
    event_dir_name_matches_module,
)
from claude_code_hooks_daemon.pseudo_events.registry import (
    enabled_pseudo_event_handler_classes,
)

# Section key for handlers driven by a pseudo-event. Prefixed so the rendered
# heading reads "Pseudo Nitpick" rather than colliding with a real event type.
PSEUDO_EVENT_SECTION_PREFIX = "pseudo_"
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue

if TYPE_CHECKING:
    from claude_code_hooks_daemon.handlers.registry import HandlerRegistry

logger = logging.getLogger(__name__)

# Behaviour tag constants for classification
_BEHAVIOR_BLOCKING = "blocking"
_BEHAVIOR_ADVISORY = "advisory"
_BEHAVIOR_CONTEXT = "context-injection"

# Config keys for plan mode detection
_MARKDOWN_ORGANIZATION_KEY = "markdown_organization"
_TRACK_PLANS_KEY = "track_plans_in_project"
_PLAN_WORKFLOW_DOCS_KEY = "plan_workflow_docs"
_OPTIONS_KEY = "options"

#: The only events under which the plan-mode handlers above are registered
#: (`markdown_organization` on PostToolUse, `plan_number_helper` on
#: PreToolUse). This is an intentional narrow subset, NOT a stale copy of the
#: wired-event catalogue: plan-mode settings can live nowhere else, so
#: widening the lookup to every wired event would find nothing more.
_PLAN_MODE_EVENT_KEYS: tuple[str, ...] = ("post_tool_use", "pre_tool_use")

# Section key for daemon plugin handlers whose event type is not recognised.
# Its heading is spelled out so a reader never mistakes the section for a
# Claude Code plugin (Plan 00468 G5).
_PLUGIN_SECTION_KEY = "plugin"
_EXTRA_SECTION_HEADINGS: dict[str, str] = {_PLUGIN_SECTION_KEY: "Daemon Plugin"}

# Type alias for collected handler data:
# (handler_name, config_key, event_type_str, priority, behavior, description, is_enabled)
CollectedHandler = tuple[str, str, str, int, str, str, bool]


class DocsGenerator:
    """Generate .claude/HOOKS-DAEMON.md from live config and handler metadata."""

    __slots__ = (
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
        pseudo_events: dict[str, Any] | None = None,
    ) -> None:
        """Initialize docs generator.

        Args:
            config: Configuration dictionary (handlers section from hooks-daemon.yaml)
            registry: Handler registry with discovered handlers
            plugins: Optional list of plugin handler instances
            project_handlers: Optional list of project handler instances
            pseudo_events: Optional ``pseudo_events:`` config section. Pseudo-event
                handlers have no ``EVENT_TYPE_MAPPING`` entry and no ``handlers:``
                block, so without this they are absent from the generated document
                entirely — as both nitpick handlers were until Plan 00237, while
                ``CLAUDE.md`` described that document as the current active handler
                summary.
        """
        self._config = config
        self._registry = registry
        self._plugins = plugins or []
        self._project_handlers = project_handlers or []
        self._pseudo_events = pseudo_events or {}

    def generate_markdown(self, include_disabled: bool = False) -> str:
        """Generate documentation markdown from live config and handlers.

        Args:
            include_disabled: Include disabled handlers in output

        Returns:
            Complete markdown document string
        """
        sections: list[str] = []

        sections.append(self._render_header())

        plan_section = self._render_plan_mode_section()
        if plan_section:
            sections.append(plan_section)

        handlers_section = self._render_handlers_section(include_disabled)
        if handlers_section:
            sections.append(handlers_section)

        sections.append(self._render_config_reference())

        return "\n\n".join(sections) + "\n"

    def active_handlers(self) -> list[CollectedHandler]:
        """List every enabled handler, the same set ``generate_markdown`` renders.

        Returns:
            One ``CollectedHandler`` per enabled built-in, pseudo-event, plugin and
            project handler, in no guaranteed order.
        """
        handlers_by_event: dict[str, list[CollectedHandler]] = {}
        self._collect_handlers(handlers_by_event, include_disabled=False)
        return [info for event_handlers in handlers_by_event.values() for info in event_handlers]

    def _render_header(self) -> str:
        """Render document header with version and timestamp."""
        from claude_code_hooks_daemon.version import __version__

        today = datetime.now().strftime("%Y-%m-%d")
        return (
            "# Hooks Daemon - Active Configuration\n\n"
            f"> Generated on {today} (v{__version__}) by `generate-docs`. "
            f"Regenerate: `{daemon_cli_command_for_docs('generate-docs')}`"
        )

    def _render_plan_mode_section(self) -> str | None:
        """Render plan mode section if track_plans_in_project is configured.

        Returns:
            Plan mode markdown section, or None if not configured.
        """
        plan_path = self._get_plan_tracking_path()
        if not plan_path:
            return None

        workflow_docs = self._get_plan_workflow_docs()
        workflow_line = ""
        if workflow_docs:
            workflow_line = f"\n**Workflow docs**: @{workflow_docs}"

        return (
            "## Plan Mode\n\n"
            "> Write plans DIRECTLY to project version control.\n\n"
            f"**Plan location**: `{plan_path}/{{number}}-{{name}}/PLAN.md`\n"
            f"**Next number**: Scan `{plan_path}/` (including `Completed/`) "
            f"for highest number, increment.{workflow_line}\n\n"
            "The redirect handler intercepts `~/.claude/plans/` writes as a safety net only."
        )

    def _render_handlers_section(self, include_disabled: bool = False) -> str | None:
        """Render active handlers grouped by event type.

        Args:
            include_disabled: Include disabled handlers

        Returns:
            Handlers markdown section, or None if no handlers found.
        """
        handlers_by_event: dict[str, list[CollectedHandler]] = {}
        self._collect_handlers(handlers_by_event, include_disabled)

        if not handlers_by_event:
            return None

        lines: list[str] = ["## Active Handlers"]

        # Render known event types in canonical order
        rendered_keys: set[str] = set()
        for event_dir_name, event_type in EVENT_TYPE_MAPPING.items():
            event_handlers = handlers_by_event.get(event_dir_name, [])
            if not event_handlers:
                continue
            rendered_keys.add(event_dir_name)
            self._render_handler_table(lines, event_type.value, event_handlers)

        # Render any extra keys (plugin/project handlers with unknown event types)
        for extra_key in sorted(handlers_by_event.keys() - rendered_keys):
            extra_handlers = handlers_by_event[extra_key]
            if extra_handlers:
                heading = _EXTRA_SECTION_HEADINGS.get(
                    extra_key, extra_key.replace("_", " ").title()
                )
                self._render_handler_table(lines, heading, extra_handlers)

        return "\n".join(lines)

    @staticmethod
    def _render_handler_table(
        lines: list[str], heading: str, handlers: list[CollectedHandler]
    ) -> None:
        """Render a handler table for one event type section.

        Args:
            lines: Output lines list to append to
            heading: Section heading (e.g., "PreToolUse")
            handlers: Handler info tuples for this section
        """
        # Ledger 00466 N7 sibling: priority alone is not a total order --
        # same-priority handlers otherwise keep whatever order
        # HandlerRegistry.list_handlers() handed back, which is driven by
        # register_all()'s two event_dir.glob("*.py") passes, wrapped in
        # sorted() here (NOT pkgutil.walk_packages() upstream of it, which
        # already sorts its own scan internally -- the glob passes are the
        # actual source of the nondeterminism). Break ties on config_key
        # (h[1], the value actually rendered in the "Handler" column) so
        # the table is a pure function of the handler set regardless.
        handlers.sort(key=lambda h: (h[3], h[1]))
        count = len(handlers)
        count_label = f"{count} handler{'s' if count != 1 else ''}"
        lines.append(f"\n### {heading} ({count_label})\n")
        lines.append("| Priority | Handler | Behaviour | Description |")
        lines.append("|----------|---------|----------|-------------|")

        for handler_info in handlers:
            _name, config_key, _evt, priority, behavior, description, _enabled = handler_info
            lines.append(f"| {priority} | {config_key} | {behavior} | {description} |")

    def _render_config_reference(self) -> str:
        """Render quick config reference section."""
        return (
            "## Quick Config Reference\n\n"
            "**Config file**: `.claude/hooks-daemon.yaml`\n"
            "**Enable/disable**: Set `enabled: true/false` under handler name\n"
            "**Handler options**: Set under `options:` key per handler"
        )

    @staticmethod
    def _extract_event_type_str(handler: object) -> str | None:
        """Extract event type string from a handler's event_type attribute."""
        raw = getattr(handler, "event_type", None)
        if raw is None:
            return None
        if hasattr(raw, "value"):
            return str(raw.value)
        return str(raw)

    def _collect_pseudo_event_handlers(
        self, handlers_by_event: dict[str, list[CollectedHandler]]
    ) -> None:
        """Add handlers driven by a pseudo-event rather than by a hook event.

        Read through the shared registry so a new pseudo-event reaches this
        document, the acceptance playbook and the CLAUDE.md injector together.
        Grouped under its own section key rather than folded into a real event
        type, because the trigger genuinely differs — a ratio on real events,
        not a hook event of its own — and a reader choosing where to add a
        handler needs to see that distinction.

        ``include_disabled`` is deliberately not honoured here: the registry
        filters on the pseudo-event's own ``enabled`` flag and its per-handler
        flags, and a disabled pseudo-event registers no chain at all, so there
        is no "disabled but present" state to report.

        Args:
            handlers_by_event: Dict to populate, keyed by section name
        """
        for pseudo_name, entries in enabled_pseudo_event_handler_classes(
            self._pseudo_events
        ).items():
            section = f"{PSEUDO_EVENT_SECTION_PREFIX}{pseudo_name}"
            for config_key, handler_class in entries.items():
                try:
                    instance = handler_class()
                    handler_info: CollectedHandler = (
                        handler_class.__name__,
                        config_key,
                        section,
                        instance.priority,
                        self._detect_behavior(instance),
                        self._get_description(handler_class),
                        True,
                    )
                    handlers_by_event.setdefault(section, []).append(handler_info)
                except Exception as exc:
                    log_and_continue(
                        logger,
                        exc,
                        reason=(
                            f"Failed to inspect pseudo-event handler {handler_class.__name__}; "
                            "doc generation lists every other handler instead of aborting"
                        ),
                        level=logging.ERROR,
                    )

    def _collect_handlers(
        self,
        handlers_by_event: dict[str, list[CollectedHandler]],
        include_disabled: bool,
    ) -> None:
        """Collect handler metadata from registry, plugins, and project handlers.

        Args:
            handlers_by_event: Dict to populate, keyed by event directory name
            include_disabled: Include disabled handlers
        """
        from claude_code_hooks_daemon.handlers.registry import (
            config_skip_reason,
            handler_config_key,
        )

        for event_dir_name in EVENT_TYPE_MAPPING:
            event_config = self._config.get(event_dir_name, {})

            for handler_class_name in self._registry.list_handlers():
                handler_class = self._registry.get_handler_class(handler_class_name)
                if not handler_class:
                    continue

                # Component match, not substring (Plan 00311 fix): a plain
                # `in` substring check on the dotted module path made every
                # `subagent_stop` handler ALSO match event_dir_name "stop",
                # because "stop" is a substring of "subagent_stop" -- the
                # handler was rendered under both the SubagentStop AND Stop
                # sections (and the Stop section's own count was inflated).
                # `event_dir_name_matches_module` compares path SEGMENTS
                # instead -- see its docstring for the two real
                # EVENT_TYPE_MAPPING substring pairs this must not conflate.
                if not event_dir_name_matches_module(event_dir_name, handler_class.__module__):
                    continue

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
                    continue

                try:
                    instance = handler_class()

                    priority = resolve_priority(handler_config, instance.priority)
                    behavior = self._detect_behavior(instance)
                    description = self._get_description(handler_class)

                    handler_info: CollectedHandler = (
                        handler_class_name,
                        config_key,
                        event_dir_name,
                        priority,
                        behavior,
                        description,
                        is_enabled,
                    )

                    if event_dir_name not in handlers_by_event:
                        handlers_by_event[event_dir_name] = []
                    handlers_by_event[event_dir_name].append(handler_info)

                except Exception as exc:
                    log_and_continue(
                        logger,
                        exc,
                        reason=(
                            f"Failed to inspect handler {handler_class_name}; doc generation "
                            "lists every other handler instead of aborting"
                        ),
                        level=logging.ERROR,
                    )

        self._collect_pseudo_event_handlers(handlers_by_event)

        # Collect from plugin handlers
        for plugin_handler in self._plugins:
            try:
                handler_name = plugin_handler.__class__.__name__
                event_type_str = self._extract_event_type_str(plugin_handler)
                # Find matching event dir name
                event_dir = self._event_type_to_dir(event_type_str) or _PLUGIN_SECTION_KEY
                behavior = self._detect_behavior(plugin_handler)
                description = self._get_description(type(plugin_handler))

                handler_info = (
                    handler_name,
                    handler_name,
                    event_dir,
                    plugin_handler.priority,
                    behavior,
                    description,
                    True,
                )
                if event_dir not in handlers_by_event:
                    handlers_by_event[event_dir] = []
                handlers_by_event[event_dir].append(handler_info)
            except Exception as exc:
                log_and_continue(
                    logger,
                    exc,
                    reason=(
                        "Failed to inspect plugin handler; doc generation lists every other "
                        "handler instead of aborting"
                    ),
                    level=logging.ERROR,
                )

        # Collect from project handlers
        for project_handler in self._project_handlers:
            try:
                handler_name = project_handler.__class__.__name__
                event_type_str = self._extract_event_type_str(project_handler)
                # Try module path for event type detection
                module = getattr(project_handler, "__module__", "") or ""
                proj_event_dir = self._event_type_to_dir(event_type_str)
                if not proj_event_dir:
                    # Fall back to module path detection. Same segment-match
                    # discriminator as the built-in-handler loop above (R4,
                    # Plan 00311 follow-up) -- a raw `in` substring check
                    # here misfiles a project handler under `stop` whenever
                    # its module/filename contains `subagent_stop`.
                    for dir_name in EVENT_TYPE_MAPPING:
                        if event_dir_name_matches_module(dir_name, module):
                            proj_event_dir = dir_name
                            break
                resolved_dir = proj_event_dir or "project"

                behavior = self._detect_behavior(project_handler)
                description = self._get_description(type(project_handler))

                handler_info = (
                    handler_name,
                    handler_name,
                    resolved_dir,
                    project_handler.priority,
                    behavior,
                    description,
                    True,
                )
                if resolved_dir not in handlers_by_event:
                    handlers_by_event[resolved_dir] = []
                handlers_by_event[resolved_dir].append(handler_info)
            except Exception as exc:
                log_and_continue(
                    logger,
                    exc,
                    reason=(
                        "Failed to inspect project handler; doc generation lists every other "
                        "handler instead of aborting"
                    ),
                    level=logging.ERROR,
                )

    @staticmethod
    def _event_type_to_dir(event_type_value: str | None) -> str | None:
        """Map an EventType value back to its directory name.

        Args:
            event_type_value: EventType string value (e.g., "PreToolUse")

        Returns:
            Directory name (e.g., "pre_tool_use"), or None if not found.
        """
        if not event_type_value:
            return None
        for dir_name, event_type in EVENT_TYPE_MAPPING.items():
            if event_type.value == event_type_value:
                return dir_name
        return None

    @staticmethod
    def _detect_behavior(instance: Any) -> str:
        """Detect handler behavior from its tags.

        Priority order: BLOCKING > ADVISORY > CONTEXT > TERMINAL/NON-TERMINAL

        Args:
            instance: Handler instance

        Returns:
            Behaviour string (e.g., "BLOCKING", "ADVISORY", "CONTEXT", "TERMINAL")
        """
        tags = getattr(instance, "tags", []) or []

        if _BEHAVIOR_BLOCKING in tags:
            return "BLOCKING"
        if _BEHAVIOR_ADVISORY in tags:
            return "ADVISORY"
        if _BEHAVIOR_CONTEXT in tags:
            return "CONTEXT"

        # Fallback to terminal status
        terminal = getattr(instance, "terminal", True)
        return "TERMINAL" if terminal else "NON-TERMINAL"

    @staticmethod
    def _get_description(handler_class: type) -> str:
        """Get handler description from class docstring.

        Uses first line of docstring via inspect.getdoc().

        Args:
            handler_class: Handler class

        Returns:
            First line of docstring, or empty string if no docstring.
        """
        doc = inspect.getdoc(handler_class)
        if not doc:
            return ""
        # Return first line only
        return doc.split("\n")[0].rstrip(".")

    def _get_plan_tracking_path(self) -> str | None:
        """Extract track_plans_in_project from config.

        Checks both post_tool_use.markdown_organization and
        pre_tool_use.plan_number_helper for the setting.

        Returns:
            Plan tracking path string, or None if not configured.
        """
        for event_type_key in _PLAN_MODE_EVENT_KEYS:
            event_config = self._config.get(event_type_key, {})

            # Check markdown_organization handler
            md_org = event_config.get(_MARKDOWN_ORGANIZATION_KEY, {})
            options = md_org.get(_OPTIONS_KEY, {})
            plan_path = options.get(_TRACK_PLANS_KEY)
            if plan_path:
                return str(plan_path)

            # Check plan_number_helper handler
            plan_helper = event_config.get("plan_number_helper", {})
            helper_options = plan_helper.get(_OPTIONS_KEY, {})
            plan_path = helper_options.get(_TRACK_PLANS_KEY)
            if plan_path:
                return str(plan_path)

        return None

    def _get_plan_workflow_docs(self) -> str | None:
        """Extract plan_workflow_docs from config.

        Returns:
            Path to workflow docs, or None if not configured.
        """
        for event_type_key in _PLAN_MODE_EVENT_KEYS:
            event_config = self._config.get(event_type_key, {})
            md_org = event_config.get(_MARKDOWN_ORGANIZATION_KEY, {})
            options = md_org.get(_OPTIONS_KEY, {})
            workflow_docs = options.get(_PLAN_WORKFLOW_DOCS_KEY)
            if workflow_docs:
                return str(workflow_docs)

        return None
