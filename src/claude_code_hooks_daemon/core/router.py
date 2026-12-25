"""Event router for directing events to appropriate handler chains.

This module provides the EventRouter class that routes hook events
to the correct handler chain based on event type.
"""

import logging
from typing import TYPE_CHECKING, Any, Final

from claude_code_hooks_daemon.core.chain import ChainExecutionResult, HandlerChain
from claude_code_hooks_daemon.core.event import EventType
from claude_code_hooks_daemon.core.hook_result import Decision, HookResult
from claude_code_hooks_daemon.core.session_start_tiers import prefix_context_with_tier
from claude_code_hooks_daemon.utils.secret_redaction import redact_structure_active
from claude_code_hooks_daemon.utils.stamped_fields import as_sent

if TYPE_CHECKING:
    from claude_code_hooks_daemon.core.handler import Handler

logger = logging.getLogger(__name__)

# Events whose chain treats a terminal ALLOW as conclusive (Plan 00242). This
# is an EVENT-level opt-in, never a handler flag: "approve and stop" is the
# meaning of a PermissionRequest approval and of nothing else.
_ALLOW_IS_FINAL_EVENTS: frozenset[EventType] = frozenset({EventType.PERMISSION_REQUEST})

# Events whose chain tags each matched handler's context with its computed
# SessionStart tier (Plan 00416 Task 1.2). SessionStart only: the mechanism in
# ``session_start_tiers`` is generic, but rendering it into the emitted block
# is specific to the one event this plan's Stop-time teeth and
# ``session-actions`` CLI both key off.
_SESSION_TIER_EVENTS: frozenset[EventType] = frozenset({EventType.SESSION_START})

# Format string for the config key disable footer appended to DENY/ASK reasons
#: The parenthesis after the config path. A disabled guard is an exception, so the
#: footer asks for the reason to be recorded beside it (Plan 00484 G4, owner ruling
#: B3: accepted now, warned for under ``strict_mode``). One text for every deny that
#: advertises how to switch its handler off.
DISABLE_FOOTER_SUFFIX: Final[str] = "(set enabled: false and record why beside it)"

_DISABLE_FOOTER_TEMPLATE = (
    "\n\nTo disable: handlers.{event_config_key}.{handler_config_key}  " + DISABLE_FOOTER_SUFFIX
)


def inject_config_key_footer(
    result: HookResult,
    event_config_key: str,
    handler: "Handler | None",
) -> None:
    """Append the config-path disable footer to a DENY/ASK result in-place.

    Single source of truth for footer injection shared by EventRouter and the
    legacy FrontController so the two cannot drift. The caller is responsible
    for resolving the producing handler and the event config key; this helper
    only formats and appends.

    Args:
        result: HookResult to potentially modify (mutated in-place)
        event_config_key: Config key for the event (e.g. "pre_tool_use")
        handler: Handler that produced the result; None disables injection
    """
    if result.decision not in (Decision.DENY, Decision.ASK):
        return
    if handler is None or not handler.advertises_disable:
        return

    footer = _DISABLE_FOOTER_TEMPLATE.format(
        event_config_key=event_config_key,
        handler_config_key=handler.config_key,
    )

    if result.reason is None:
        result.reason = footer.lstrip("\n")
    else:
        result.reason = result.reason + footer


class EventRouter:
    """Routes hook events to appropriate handler chains.

    Maintains a separate handler chain for each event type and routes
    incoming events to the correct chain for processing.

    Attributes:
        chains: Mapping of event type to handler chain
    """

    __slots__ = ("_chains",)

    def __init__(self) -> None:
        """Initialise router with empty chains for all event types.

        PermissionRequest is the one chain where a terminal ALLOW concludes the
        request (Plan 00242): approving a permission IS the answer, so
        ``auto_approve_reads`` approving and stopping is the intended semantic.
        Every other chain lets an ALLOW fall through to the next handler.
        """
        self._chains: dict[EventType, HandlerChain] = {
            event_type: HandlerChain(
                event_type=event_type.value,
                allow_is_final=event_type in _ALLOW_IS_FINAL_EVENTS,
                context_transform=(
                    prefix_context_with_tier if event_type in _SESSION_TIER_EVENTS else None
                ),
            )
            for event_type in EventType
        }

    def get_chain(self, event_type: EventType) -> HandlerChain:
        """Get the handler chain for an event type.

        Args:
            event_type: Event type to get chain for

        Returns:
            Handler chain for the event type
        """
        return self._chains[event_type]

    def register(self, event_type: EventType, handler: "Handler") -> None:
        """Register a handler for a specific event type.

        Args:
            event_type: Event type to register handler for
            handler: Handler to register
        """
        chain = self._chains[event_type]
        chain.add(handler)
        logger.debug(
            "Registered handler %s for %s (priority=%d, terminal=%s)",
            handler.name,
            event_type.value,
            handler.priority,
            handler.terminal,
        )

    def register_for_all(self, handler: "Handler") -> None:
        """Register a handler for all event types.

        Args:
            handler: Handler to register
        """
        for event_type in EventType:
            self.register(event_type, handler)

    def unregister(self, event_type: EventType, handler_name: str) -> bool:
        """Unregister a handler by name from a specific event type.

        Args:
            event_type: Event type to unregister from
            handler_name: Name of handler to remove

        Returns:
            True if handler was found and removed
        """
        return self._chains[event_type].remove(handler_name)

    def route(
        self,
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
        """Route an event to its handler chain.

        Args:
            event_type: Type of hook event
            hook_input: Hook input dictionary
            strict_mode: If True, FAIL FAST on handler exceptions (fail-closed)
            collect_all: ``daemon.chain.collect_all_violations`` (Plan 00242):
                keep running after a deny and merge every violation into one
                response. See ``HandlerChain.execute``.
            deadline_seconds: ``daemon.chain.deadline_seconds`` (Plan 00466
                N25/N34): a per-event chain deadline, also bounding each
                handler's own call. See ``HandlerChain.execute``.
            max_safety_input_bytes: ``daemon.chain.max_safety_input_bytes``
                (Plan 00466 N34 remedy 3). See ``HandlerChain.execute``.
            arrival_time: ``time.perf_counter()`` reading taken at request
                arrival (Plan 00466 N40 M1). See ``HandlerChain.execute``.
            capacity_exempt: Dispatch without a slot of the shared pool
                (Plan 00533). See ``HandlerChain.execute``.

        Returns:
            Execution result from the handler chain
        """
        chain = self._chains[event_type]
        logger.debug(
            "Routing %s event to chain with %d handlers",
            event_type.value,
            len(chain),
        )

        # DEBUG: Log full hook_input for PreToolUse to debug pipe blocker.
        # Plan 00201: redacted BEFORE serialisation — this fires unconditionally,
        # ahead of any handler (including sensitive_content) getting a chance to
        # deny the event, so it is a leak vector independent of the dispatch
        # decision. get_active_secret_terms() is process-lifetime cached, so
        # this costs a dict lookup on the hot path, not a file read.
        if event_type == EventType.PRE_TOOL_USE:
            import json

            payload = redact_structure_active(as_sent(hook_input))
            logger.debug(
                "PRE_TOOL_USE hook_input:\n%s",
                json.dumps(payload, indent=2, default=str),
            )

        execution_result = chain.execute(
            hook_input,
            strict_mode=strict_mode,
            collect_all=collect_all,
            deadline_seconds=deadline_seconds,
            max_safety_input_bytes=max_safety_input_bytes,
            arrival_time=arrival_time,
            capacity_exempt=capacity_exempt,
        )

        # Inject config key footer into DENY/ASK results
        self._inject_config_key_footer(execution_result, event_type, chain)

        return execution_result

    def _inject_config_key_footer(
        self,
        execution_result: ChainExecutionResult,
        event_type: EventType,
        chain: HandlerChain,
    ) -> None:
        """Append config path footer to DENY/ASK results.

        Modifies the result in-place to include the fully-qualified config
        path so users can easily disable the handler that blocked them.

        Args:
            execution_result: Result from chain execution
            event_type: Event type for building config path
            chain: Handler chain to look up handler config_key
        """
        result = execution_result.result
        if result.decision not in (Decision.DENY, Decision.ASK):
            return

        # Attribute the footer to the handler that OWNS the restrictive
        # decision (Plan 00144: a non-terminal deny now survives later
        # handlers, so "last executed" would name the wrong config key).
        handler_name = execution_result.decided_by or execution_result.terminated_by
        if handler_name is None:
            # Fallback: last executed handler
            if execution_result.handlers_executed:
                handler_name = execution_result.handlers_executed[-1]
            else:
                return

        handler = chain.get(handler_name)

        # event_type.name is SCREAMING_SNAKE_CASE (e.g. PRE_TOOL_USE)
        # .lower() gives the config key format (e.g. pre_tool_use)
        event_config_key = event_type.name.lower()
        inject_config_key_footer(result, event_config_key, handler)

    def route_by_string(self, event_type_str: str, hook_input: dict[str, Any]) -> HookResult:
        """Route with string event type.

        Convenience method that converts string event type.

        Args:
            event_type_str: Event type as string
            hook_input: Raw hook input dictionary

        Returns:
            HookResult from chain execution
        """
        event_type = EventType.from_string(event_type_str)
        result = self.route(event_type, hook_input)
        return result.result

    def get_all_handlers(self) -> dict[str, list["Handler"]]:
        """Get all registered handlers grouped by event type.

        Returns:
            Dictionary mapping event type name to list of handlers
        """
        return {
            event_type.value: list(chain.handlers) for event_type, chain in self._chains.items()
        }

    def get_handler_count(self) -> dict[str, int]:
        """Get handler count for each event type.

        Returns:
            Dictionary mapping event type name to handler count
        """
        return {event_type.value: len(chain) for event_type, chain in self._chains.items()}

    def clear(self) -> None:
        """Remove all handlers from all chains."""
        for chain in self._chains.values():
            chain.clear()

    def __repr__(self) -> str:
        """Return string representation."""
        counts = self.get_handler_count()
        total = sum(counts.values())
        return f"EventRouter(total_handlers={total}, by_type={counts})"
