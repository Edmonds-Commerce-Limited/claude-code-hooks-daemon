"""Handler chain execution logic.

This module provides the HandlerChain class that executes handlers in
priority order and merges their results into one response.

Terminality is a property of the DECISION, not of the handler (Plan 00242):

- A restrictive decision (deny/ask/defer) from a ``terminal`` handler may end
  the chain — nothing later can un-deny it, so stopping is safe and cheap.
- An ALLOW/advisory result NEVER ends the chain, whatever the handler's
  ``terminal`` flag says. "I allow this, therefore nobody else may look" is
  not a coherent claim, and honouring it is how a terminal advisory ALLOW
  silently disabled every successor (the Plan 00241 defect class).
- The one exception is per-EVENT, not global: a chain built with
  ``allow_is_final=True`` (PermissionRequest, where "approve and stop" IS the
  semantic) lets a terminal ALLOW conclude the request.

The merge is most-restrictive-wins (Plan 00144); the FIRST restrictive handler
owns both the reason shown and the ``To disable:`` attribution (Task 3.3).
"""

import copy
import json
import logging
import re
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

from claude_code_hooks_daemon.constants import HandlerTag, HookInputField, Priority
from claude_code_hooks_daemon.constants.deny_cause import DenyCause
from claude_code_hooks_daemon.core.bounded_dispatch import (
    BoundedDispatcher,
    DispatchSaturated,
    DispatchTimeout,
    get_default_dispatcher,
)
from claude_code_hooks_daemon.core.dispatch_cancellation import (
    DispatchCancellation,
    bind_dispatch_cancellation,
    is_dispatch_cancelled,
    reset_dispatch_cancellation,
)
from claude_code_hooks_daemon.core.handler_scope import probe_only_handler, scope_admits
from claude_code_hooks_daemon.core.hook_result import Decision, HookResult
from claude_code_hooks_daemon.core.rule import RuleFormatter
from claude_code_hooks_daemon.utils.name_preview import capped_names
from claude_code_hooks_daemon.utils.request_memo import request_memo_scope
from claude_code_hooks_daemon.utils.shell_segmentation import bind_event_cwd, reset_event_cwd

if TYPE_CHECKING:
    from claude_code_hooks_daemon.core.handler import Handler

logger = logging.getLogger(__name__)

# The deny reason a chain gets when it was cut off before its verdict.
NOT_JUDGED_IN_TIME_PREFIX = "chain: not judged in time"
#: Most handler names an overrun deny lists as "not started"; the rest are "+N more".
_NOT_STARTED_NAME_CAP = 5
#: How many finished handlers an overrun deny names, and the seconds one must have taken.
_SLOWEST_NAME_CAP = 3
_SLOWEST_MIN_SECONDS = 0.5

# Events whose chain is allowed, not denied, when it overruns its budget (#800).
_NEVER_HELD_ON_OVERRUN_EVENTS: frozenset[str | None] = frozenset({"Stop", "SubagentStop"})
DISPATCH_SATURATED_DETAIL = "dispatch pool saturated"
# The whole reason for a refusal by a full pool (Plan 00533, issue #124).
# init.sh carries a verbatim copy: on the exact recovery command it treats a
# deny starting with this like a transport failure, which it lets through.
DISPATCH_SATURATED_REASON = f"{NOT_JUDGED_IN_TIME_PREFIX} ({DISPATCH_SATURATED_DETAIL})"

# Decisions that restrict the tool call. Once any handler records one, later
# laxer results (ALLOW/CONTINUE) must never overwrite it — the most
# restrictive decision wins across the whole chain (Plan 00144).
_RESTRICTIVE_DECISIONS: frozenset[Decision] = frozenset(
    {Decision.DENY, Decision.ASK, Decision.DEFER}
)


def handler_sort_key(handler: "Handler") -> tuple[bool, int, str]:
    """The order a chain runs handlers in: slow sweeps last, then priority, then name.

    The one definition, so a test of "what runs after what" cannot drift from the chain.
    """
    return (HandlerTag.SLOW_SWEEP in handler.tags, handler.priority, handler.name)


def autonomy_allowed(hook_input: dict[str, Any]) -> bool:
    """Whether autonomy runs for this event's session (Plan 00498).

    Imported on use: ``utils.autonomy`` reads the config models and
    ``ProjectContext``, both of which import this package.
    """
    from claude_code_hooks_daemon.utils.autonomy import autonomy_allowed as _allowed

    return _allowed(hook_input)


def is_restrictive(decision: Decision | str | None) -> bool:
    """True when ``decision`` restricts the tool call (deny/ask/defer)."""
    return decision in _RESTRICTIVE_DECISIONS


_HEADLINE_RULE_ID = re.compile(r"BLOCKED \[(?P<rule_id>R-[A-Z0-9]+(?:-[A-Z0-9]+)*)\]")


def _append_fix_footer(handler: "Handler", result: HookResult) -> None:
    """End ``result``'s reason with its rule's Fix and explain-rule pointer (Plan 00644).

    The one place every restrictive result passes, so a hand-written reason
    gets the footer with no change to its handler, after any text the handler
    put below ``verbose()``. The rule is ``result.rule``, else the first
    ``BLOCKED [ID]`` headline opening the reason (``RuleFormatter.headline``, which
    every ``verbose``/``terse``/``under_rule`` message leads with) when the
    handler declares that ID: a multi-rule handler that names no ``rule=``
    still gets its footer. Only the footer reads the headline; the verdict
    log's ``rule`` stays as the result set it (N393). A result with no reason,
    or no rule the handler declares, is left alone; a reason already carrying
    the pointer is unchanged (``with_fix_footer``).
    """
    if not result.reason:
        return
    declared = {rule.rule_id: rule for rule in handler.get_rules()}
    rule_id = result.rule
    if rule_id is None:
        # The headline is the FIRST line; a later `BLOCKED [ID]` is quoted text
        # (a command or file content echoed back), never the deny's own rule.
        match = _HEADLINE_RULE_ID.match(result.reason.lstrip())
        rule_id = match.group("rule_id") if match else None
    rule = declared.get(rule_id) if rule_id is not None else None
    if rule is None:
        return
    result.reason = RuleFormatter().with_fix_footer(result.reason, rule)


def _safety_payload_size(hook_input: dict[str, Any]) -> int:
    """Best-effort byte size of the WHOLE ``tool_input``, whatever shape it takes.

    Plan 00466 n24 security review (B1, m5): serialises the whole
    ``tool_input`` dict rather than summing a fixed field list. A fixed list
    (the original ``command``/``content``/``new_string``/``old_string``)
    missed MultiEdit's ``edits[]``, NotebookEdit's ``new_source`` and, most
    importantly, Write/Edit's own ``file_path`` -- B2's actual attack vector
    is a ~90 KB path that never touches ``content`` at all. Deliberately NOT
    the whole ``hook_input``: an unrelated large top-level field (e.g. a long
    ``transcript_path``) must never count against a SAFETY handler's own
    input-size cap, since ``transcript_path`` sits outside ``tool_input``.

    ``surrogatepass`` and the broad ``except`` are both deliberate and load
    -bearing, not merely defensive style: a lone UTF-16 surrogate in a JSON
    string (``str.encode``'s strict default raises ``UnicodeEncodeError`` on
    one; the daemon's own ``json.loads`` produces exactly this from a
    ``"\\ud800"`` escape, which a model's tool arguments can carry) crashed
    this function outside every handler's own try/except, on the PreToolUse
    hot path, with `max_safety_input_bytes` on by default -- a real
    regression this branch introduced (n24 review B1). This function must
    NEVER raise; an unmeasurable ``tool_input`` reads as size 0.
    ``HandlerChain.execute`` also wraps the call site as defence in depth for
    whatever this still cannot foresee.
    """
    tool_input = hook_input.get(HookInputField.TOOL_INPUT)
    if not isinstance(tool_input, dict):
        return 0
    try:
        serialised = json.dumps(tool_input, ensure_ascii=False)
    except (TypeError, ValueError):
        return 0
    return len(serialised.encode("utf-8", "surrogatepass"))


# Result fields that carry INFORMATION rather than a decision, and so travel
# like ``context``: whichever result wins the decision, the first handler to
# set one of these owns it. Without this merge a contentless early ALLOW —
# the shape produced by a deliberately broad matches() whose handle() finds
# nothing — becomes the incumbent under most-restrictive-wins and every later
# handler's remedy text and input rewrite is dropped from the response.
_ACCUMULATED_RESULT_FIELDS: tuple[str, ...] = ("guidance", "updated_input", "worktree_path")

#: A bare Python class name, bounded: what ``HandlerVerdict.exc`` may hold (GitHub #999).
_CLASS_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,99}")

#: The ``handler`` of a verdict the chain itself made, when it denied before any handler
#: judged the call (GitHub #999). No handler is charged with a deny it never made.
CHAIN_VERDICT_HANDLER: Final[str] = "chain"


def _carry_halt_request(winner: HookResult, results: Sequence[HookResult]) -> None:
    """Make a handler's turn-halt request survive the merge (Plan 00479 Task 4.2).

    A halt is a refusal's property, not information, so it cannot ride the
    first-set-wins rule above: it must reach the response whichever restrictive
    result won the decision. The first halting result's stop reason is used.
    When the winner is a laxer refusal (ask/defer) the halting deny outranks it
    and takes over the decision and reason; a deny winner keeps its own reason.
    """
    if winner.halt_turn:
        return
    halting = next((result for result in results if result.halt_turn), None)
    if halting is None:
        return
    if winner.decision != Decision.DENY:
        winner.decision = Decision.DENY
        winner.reason = halting.reason
    winner.halt_turn = True
    winner.stop_reason = halting.stop_reason or halting.reason


def carry_accumulated_fields(winner: HookResult, results: Sequence[HookResult]) -> None:
    """Merge every matched result's information fields onto the winning result.

    ``guidance``, ``updated_input`` and ``worktree_path`` are accumulated
    information, not a decision. The winner's own value always takes
    precedence — an ALLOW's guidance never displaces a DENY's, and nothing
    here touches ``reason`` — and any of the three the winner leaves unset is
    filled from the FIRST matched result that set it, the same first-wins rule
    the reason and the ``To disable:`` footer already follow.

    ``rule`` is deliberately treated differently: it sub-classifies the ONE
    decision that produced it, so it is only carried between results that
    agree on restrictiveness. An advisory's rule must never be reported as
    the rule that denied a call.

    Args:
        winner: The merged result the chain will return; mutated in place.
        results: Every matched handler's result, in chain order.
    """
    for field_name in _ACCUMULATED_RESULT_FIELDS:
        if getattr(winner, field_name) is not None:
            continue
        for result in results:
            value = getattr(result, field_name)
            if value is not None:
                setattr(winner, field_name, value)
                break

    _carry_halt_request(winner, results)

    if winner.rule is None:
        winner_restrictive = is_restrictive(winner.decision)
        for result in results:
            if result.rule is not None and is_restrictive(result.decision) == winner_restrictive:
                winner.rule = result.rule
                break


# Collect-all response bounds (Plan 00242 Task 3.4). The lead deny is never
# cut; everything after it is. Worst case beyond the lead is
# 4 x 1500 + 8 x 160 + framing, a little under 8 KB — well inside what a
# single deny reason already reaches today (sed_blocker's runs to ~5 KB).
COLLECT_ALL_MAX_EXTRA_DENIES = 4
COLLECT_ALL_DENY_EXCERPT_CHARS = 1500
COLLECT_ALL_MAX_ADVISORY_ROWS = 8
COLLECT_ALL_ADVISORY_EXCERPT_CHARS = 160

_COLLECT_ALL_DENY_HEADER = "--- Also denied by: {handler} ---"
_COLLECT_ALL_TRUNCATED = "\n[... truncated: {dropped} more characters]"
_COLLECT_ALL_ADVISORY_HEADER = "Advisories from this call (full text in additionalContext):"


def _excerpt(text: str, limit: int) -> str:
    """The first ``limit`` characters of ``text``, flagged when cut."""
    if len(text) <= limit:
        return text
    return text[:limit] + _COLLECT_ALL_TRUNCATED.format(dropped=len(text) - limit)


def _deny_excerpt(reason: str) -> str:
    """A secondary deny cut to the excerpt bound, its Fix footer kept whole (Plan 00644)."""
    body, footer = RuleFormatter.split_fix_footer(reason)
    return _excerpt(body, COLLECT_ALL_DENY_EXCERPT_CHARS) + footer


def _advisory_cell(result: HookResult) -> str:
    """One table cell: the first non-empty line of the first context entry."""
    first_line = next(
        (line.strip() for entry in result.context for line in entry.splitlines() if line.strip()),
        "",
    )
    cell = first_line.replace("|", "\\|")
    if len(cell) > COLLECT_ALL_ADVISORY_EXCERPT_CHARS:
        cell = cell[:COLLECT_ALL_ADVISORY_EXCERPT_CHARS].rstrip() + "..."
    return cell


def merge_violations(
    lead_reason: str | None,
    denials: list[tuple[str, HookResult]],
    advisories: list[tuple[str, HookResult]],
) -> str:
    """Build the one merged reason for collect-all mode (Plan 00242 Phase 3).

    ``denials`` are in chain order, so the first is the lead — the highest
    priority deny, which also owns ``decided_by`` and hence the ``To
    disable:`` footer the router appends afterwards. Every other deny follows
    as a bounded excerpt naming its handler; beyond the bound the handlers
    are still NAMED, so no violation is silent. Advisories become one table
    (their full text still travels as ``additionalContext``).

    Args:
        lead_reason: The lead deny's own reason (may be None).
        denials: ``(handler_name, result)`` for every restrictive result.
        advisories: ``(handler_name, result)`` for every advisory result
            that carried context.

    Returns:
        The merged reason text.
    """
    sections: list[str] = [lead_reason or ""]

    extra = denials[1:]
    for name, result in extra[:COLLECT_ALL_MAX_EXTRA_DENIES]:
        sections.append(
            _COLLECT_ALL_DENY_HEADER.format(handler=name)
            + "\n"
            + _deny_excerpt(result.reason or "")
        )
    overflow = extra[COLLECT_ALL_MAX_EXTRA_DENIES:]
    if overflow:
        # Each named with its rule ID, so `explain-rule` still reaches its fix.
        names = ", ".join(
            f"{name} [{result.rule}]" if result.rule else name for name, result in overflow
        )
        sections.append(f"({len(overflow)} more denies not shown in full: {names})")

    if advisories:
        rows = ["| Handler | Advisory |", "| --- | --- |"]
        for name, result in advisories[:COLLECT_ALL_MAX_ADVISORY_ROWS]:
            rows.append(f"| {name} | {_advisory_cell(result)} |")
        table = _COLLECT_ALL_ADVISORY_HEADER + "\n\n" + "\n".join(rows)
        hidden = advisories[COLLECT_ALL_MAX_ADVISORY_ROWS:]
        if hidden:
            names = ", ".join(name for name, _ in hidden)
            table += f"\n({len(hidden)} more advisories: {names})"
        sections.append(table)

    return "\n\n".join(section for section in sections if section)


@dataclass(frozen=True, slots=True)
class HandlerVerdict:
    """One matched handler's OWN decision from a single chain execution.

    Plan 00209 (verdict log): the chain-level ``ChainExecutionResult.result``
    is the MERGED outcome (most-restrictive-decision-wins, Plan 00144), which
    is the wrong thing to attribute to every matched handler — a non-terminal
    handler whose deny is superseded by nothing still made a real decision,
    and a handler whose result got overridden by an earlier restrictive
    decision still deserves its own accurate record. This is captured once,
    here, in the chain loop — not by each handler opting in.

    Attributes:
        handler: Name of the handler that produced this verdict.
        decision: The handler's OWN decision (never the chain's merged one).
        terminal: Whether this handler is registered as terminal.
        rule: The rule ID the result carries (``HookResult.rule``). None for a
            non-restrictive result that names none, and for a restrictive one
            from a handler that declares several rules and names none; the
            verdict log records it as null in that case.
    """

    handler: str
    decision: Decision
    terminal: bool
    rule: str | None = None
    #: Why a fail-closed deny did not judge the call (GitHub #999): a declared label only.
    cause: DenyCause | None = None
    #: The class name of the exception behind ``cause``, never its message.
    exc: str | None = None

    def __post_init__(self) -> None:
        """Keep the verdict log metadata only: a declared label and a bare class name."""
        if self.cause is not None and not isinstance(self.cause, DenyCause):
            raise TypeError(f"cause must be a DenyCause, not {type(self.cause).__name__}")
        if self.exc is not None and not _CLASS_NAME.fullmatch(self.exc):
            raise ValueError("exc must be an exception class name")


def _chain_verdict(cause: DenyCause, exc_name: str | None = None) -> HandlerVerdict:
    """The verdict of a deny the chain made before any handler judged the call (GitHub #999)."""
    return HandlerVerdict(
        handler=CHAIN_VERDICT_HANDLER,
        decision=Decision.DENY,
        terminal=True,
        cause=cause,
        exc=exc_name if exc_name is not None and _CLASS_NAME.fullmatch(exc_name) else None,
    )


def _crash_verdict(handler: "Handler", error: BaseException) -> HandlerVerdict:
    """The verdict of a handler whose raise the chain turned into a deny (GitHub #999)."""
    name = type(error).__name__
    return HandlerVerdict(
        handler=handler.name,
        decision=Decision.DENY,
        terminal=handler.terminal,
        cause=DenyCause.HANDLER_EXCEPTION,
        exc=name if _CLASS_NAME.fullmatch(name) else None,
    )


@dataclass(slots=True)
class ChainExecutionResult:
    """Result of handler chain execution.

    Attributes:
        result: The final HookResult
        handlers_executed: List of handler names that were executed
        handlers_matched: List of handler names that matched
        execution_time_ms: Total execution time in milliseconds
        terminated_by: Handler name that terminated the chain (if any)
        decisions: Per-handler verdicts (Plan 00209) — one entry per matched
            handler that returned a decision, and one per handler whose raise
            the chain turned into a deny (cause ``handler-exception``, GitHub
            #999). A raise the chain fails open on makes no verdict. A deny the
            chain makes before any handler judged (the input size could not be
            measured, or the dispatch never returned) is one verdict under
            ``CHAIN_VERDICT_HANDLER``.
    """

    result: HookResult
    handlers_executed: list[str] = field(default_factory=list)
    handlers_matched: list[str] = field(default_factory=list)
    execution_time_ms: float = 0.0
    terminated_by: str | None = None
    # Handler that OWNS the restrictive decision (deny/ask), when any — the
    # correct attribution target for the "To disable:" footer (Plan 00144).
    decided_by: str | None = None
    decisions: list[HandlerVerdict] = field(default_factory=list)


@dataclass(slots=True)
class _ChainProgress:
    """What one chain run has recorded so far, shared with the thread running it.

    The handler loop appends to these lists as each handler returns. When the
    whole-chain budget expires while a later handler is still running, the
    caller reads them to keep the output of every handler that had already
    finished, instead of discarding all of it.
    """

    accumulated_context: list[str] = field(default_factory=list)
    handlers_executed: list[str] = field(default_factory=list)
    handlers_matched: list[str] = field(default_factory=list)
    decisions: list[HandlerVerdict] = field(default_factory=list)
    matched_results: list[HookResult] = field(default_factory=list)
    denials: list[tuple[str, HookResult]] = field(default_factory=list)
    advisories: list[tuple[str, HookResult]] = field(default_factory=list)
    # (how many handlers the loop has begun, when the last of them began on the
    # chain clock). ONE field, assigned in one statement and read once, so a
    # reader never pairs one handler's index with the next one's start time.
    current: tuple[int, float] = (0, 0.0)
    # When each handler began, on the chain clock: the next one's start is its end.
    began: list[float] = field(default_factory=list)
    # True once the handler loop has exited (ran out of handlers, or broke at a
    # terminal one). From then on no handler is running or waiting to run, so a
    # budget that expires afterwards (in the commit) cut short nobody's output.
    loop_exited: bool = False

    @property
    def entered(self) -> int:
        """How many handlers the loop has begun.

        The last one begun was still running when the budget expired; every
        one after it never started.
        """
        return self.current[0]

    def unfinished(self, handlers: "list[Handler]") -> "list[Handler]":
        """The handlers whose output was cut off: none once the loop has exited.

        While the loop is still going, the last one begun was running and every
        one after it was still waiting to run.
        """
        if self.loop_exited:
            return []
        return handlers[max(self.entered - 1, 0) :]

    def overrun_clause(self, handlers: "list[Handler]", now: float) -> str:
        """Who was running when the budget ran out, and which blockers never started.

        ``running: unknown`` when no handler had begun (the run's thread never
        got going), so a guess is never offered. Only BLOCKING handlers are
        listed as not started, capped at ``_NOT_STARTED_NAME_CAP`` names.
        """
        entered, entered_at = self.current
        if self.loop_exited:
            return "running: none (handlers done)"
        if entered == 0:
            running = "running: unknown"
        else:
            running = (
                f"running: {handlers[entered - 1].name} ({max(now - entered_at, 0.0):.2f}s so far)"
            )
        clause = f"{running}{self._slowest_clause(handlers)}"
        waiting = [h.name for h in handlers[entered:] if HandlerTag.BLOCKING in h.tags]
        if not waiting:
            return clause
        return f"{clause}; not started: {capped_names(waiting, _NOT_STARTED_NAME_CAP)}"

    def _slowest_clause(self, handlers: "list[Handler]") -> str:
        """The finished handlers that used the most time, slowest first; empty when all were quick.

        The one still running is often not the one that used up the budget (#1067).
        """
        began = list(self.began)
        took = [
            (end - start, handler.name)
            for handler, start, end in zip(handlers, began, began[1:], strict=False)
            if end - start >= _SLOWEST_MIN_SECONDS
        ]
        took.sort(key=lambda item: item[0], reverse=True)
        named = ", ".join(f"{name} ({seconds:.2f}s)" for seconds, name in took[:_SLOWEST_NAME_CAP])
        return f"; slowest finished: {named}" if named else ""

    def snapshot(self) -> "_ChainProgress":
        """A copy the caller can read and mutate while the run's thread keeps going.

        The results are deep-copied, because the abandoned thread still holds
        the originals and merges into them when its loop ends. One ``deepcopy``
        call covers all three result collections, so a result that is in
        ``matched_results`` and in ``denials`` stays one object in the copy.
        """
        matched_results, denials, advisories = copy.deepcopy(
            (list(self.matched_results), list(self.denials), list(self.advisories))
        )
        return _ChainProgress(
            accumulated_context=list(self.accumulated_context),
            handlers_executed=list(self.handlers_executed),
            handlers_matched=list(self.handlers_matched),
            decisions=list(self.decisions),
            matched_results=matched_results,
            denials=denials,
            advisories=advisories,
            current=self.current,
            began=list(self.began),
            loop_exited=self.loop_exited,
        )

    def leading_result(self) -> HookResult | None:
        """The result the merge rule picks: first restrictive, else first recorded."""
        for result in self.matched_results:
            if is_restrictive(result.decision):
                return result
        return self.matched_results[0] if self.matched_results else None


def _assemble_final_result(
    final_result: HookResult | None,
    progress: _ChainProgress,
    *,
    collect_all: bool,
) -> HookResult:
    """Turn a run's recorded progress into the one merged response.

    Shared by a run that completed and by a run the caller abandoned at its
    budget, so both merge context, guidance and violations the same way.

    Args:
        final_result: The winning result the loop settled on, or None.
        progress: The run's recorded progress.
        collect_all: See :meth:`HandlerChain.execute`.

    Returns:
        The merged HookResult.
    """
    if final_result is None:
        final_result = HookResult.allow()

    if collect_all and is_restrictive(final_result.decision) and progress.denials:
        final_result.reason = merge_violations(
            final_result.reason, progress.denials, progress.advisories
        )

    # The merged response carries EVERY matched handler's context, in
    # chain order — the winning result's own lines are already among them.
    if final_result.context != progress.accumulated_context:
        final_result.context = list(progress.accumulated_context)

    # ...and, on the same principle, every matched handler's guidance,
    # input rewrite and worktree path. The decision stays
    # most-restrictive-wins; these fields are information, so the winner
    # only owns the ones it set itself.
    carry_accumulated_fields(final_result, progress.matched_results)

    for name in progress.handlers_matched:
        final_result.add_handler(name)
    return final_result


class HandlerChain:
    """Executes handlers in priority order.

    Implements the Chain of Responsibility pattern with support for:
    - Priority-based ordering (lower = earlier)
    - A restrictive decision from a terminal handler ending the chain
    - Every result's context accumulated into the merged response
    - Error handling with fail-open semantics

    Attributes:
        allow_is_final: Event-level opt-in (Plan 00242). When True, a
            terminal handler's ALLOW concludes the chain — the PermissionRequest
            semantic, where an approval IS the answer. False everywhere else:
            an ALLOW never ends the chain.
    """

    __slots__ = (
        "_duplicate_names_reported",
        "_handlers",
        "_sorted",
        "allow_is_final",
        "context_transform",
        "event_type",
    )

    def __init__(
        self,
        *,
        event_type: str | None = None,
        allow_is_final: bool = False,
        context_transform: "Callable[[Handler, list[str]], list[str]] | None" = None,
    ) -> None:
        """Initialise empty handler chain.

        Args:
            event_type: Name of the event this chain serves; used only to
                make a duplicate-registration error say where it happened.
            allow_is_final: Let a terminal ALLOW end the chain (see class
                docstring). Keyword-only so the opt-in is always spelled out.
            context_transform: Optional per-handler post-processing applied to
                a matched handler's OWN context lines, right after
                ``handle()`` returns and before they are flattened into the
                merged response — the only point in dispatch where a context
                line is still paired with the handler that produced it. Never
                called for a handler whose context is empty. ``HandlerChain``
                stays event-agnostic: it knows nothing about what the
                transform does (Plan 00416's SessionStart tier tagging is one
                caller; the router wires that in, not this class).
        """
        self._handlers: list[Handler] = []
        self._sorted = True
        self.event_type = event_type
        self._duplicate_names_reported: set[str] = set()
        self.allow_is_final = allow_is_final
        self.context_transform = context_transform

    def add(self, handler: "Handler") -> None:
        """Add a handler to the chain.

        A second handler with the same name is still added (raising could take
        down startup, skipping could hide a real handler) but is logged at
        ERROR, once per name, so a duplicate registration is never silent.

        Args:
            handler: Handler to add
        """
        if handler.name not in self._duplicate_names_reported:
            existing = self.get(handler.name)
            if existing is not None:
                self._duplicate_names_reported.add(handler.name)
                logger.error(
                    "Duplicate handler name %r on the %s chain: priorities %s and %s",
                    handler.name,
                    self.event_type or "unnamed",
                    existing.priority,
                    handler.priority,
                )
        self._handlers.append(handler)
        self._sorted = False

    def remove(self, handler_name: str) -> bool:
        """Remove a handler by name.

        Args:
            handler_name: Name of handler to remove

        Returns:
            True if handler was found and removed
        """
        for i, handler in enumerate(self._handlers):
            if handler.name == handler_name:
                del self._handlers[i]
                return True
        return False

    def get(self, handler_name: str) -> "Handler | None":
        """Get a handler by name.

        Args:
            handler_name: Name of handler to find

        Returns:
            Handler if found, None otherwise
        """
        for handler in self._handlers:
            if handler.name == handler_name:
                return handler
        return None

    def clear(self) -> None:
        """Remove all handlers from the chain."""
        self._handlers.clear()
        self._sorted = True

    @property
    def handlers(self) -> list["Handler"]:
        """Get handlers in priority order (then alphabetically by name for ties)."""
        if not self._sorted:
            # Defence in depth: fix any None priorities before sorting (Plan 00070)
            for handler in self._handlers:
                if handler.priority is None:
                    logger.warning(
                        "Handler '%s' has None priority — applying default (%d). "
                        "Set an explicit priority in the handler or config.",
                        handler.name,
                        Priority.DEFAULT,
                    )
                    handler.priority = Priority.DEFAULT

            # Check for duplicate priorities and log warnings
            priority_map: dict[int, list[str]] = {}
            for handler in self._handlers:
                if handler.priority not in priority_map:
                    priority_map[handler.priority] = []
                priority_map[handler.priority].append(handler.name)

            # Log warnings for duplicate priorities
            for priority, handler_names in priority_map.items():
                if len(handler_names) > 1:
                    sorted_names = sorted(handler_names)
                    logger.debug(
                        f"Duplicate priority {priority} detected for handlers: {', '.join(sorted_names)}. "
                        f"Using alphabetical order for determinism: {' -> '.join(sorted_names)}"
                    )

            # Slow sweeps last, then priority, then alphabetically by name for determinism
            self._handlers.sort(key=handler_sort_key)
            self._sorted = True
        return self._handlers

    def __len__(self) -> int:
        """Return number of handlers in chain."""
        return len(self._handlers)

    def __iter__(self) -> Iterator["Handler"]:
        """Iterate over handlers in priority order."""
        return iter(self.handlers)

    def execute(
        self,
        hook_input: dict[str, Any],
        strict_mode: bool = False,
        *,
        collect_all: bool = False,
        deadline_seconds: float | None = None,
        max_safety_input_bytes: int | None = None,
        dispatcher: "BoundedDispatcher[object] | None" = None,
        arrival_time: float | None = None,
        capacity_exempt: bool = False,
    ) -> ChainExecutionResult:
        """Execute the handler chain for an event.

        Handlers are executed in priority order. Every matched handler's
        context is accumulated. A restrictive decision (deny/ask/defer) from a
        terminal handler ends the chain; an ALLOW never does (unless this
        chain was built with ``allow_is_final=True``).

        A handler tagged both ``HandlerTag.SAFETY`` and ``HandlerTag.BLOCKING``
        that raises always denies, whatever ``strict_mode`` says (Plan 00466
        N24): a safety guard that crashed has not judged the call, so
        treating that as "no match" would be a bypass. A non-safety or
        advisory handler that raises keeps the ``strict_mode`` behaviour
        below unchanged.

        ``deadline_seconds`` (Plan 00466 N25) closes a related gap: the
        CLIENT's own socket timeout (30s, well above any daemon-side budget
        here) fails the WHOLE chain open on expiry, so a merely slow handler
        bypassed every guard behind it, not just itself. Checked once per
        handler, before it runs: once exceeded, a SAFETY+BLOCKING handler not
        yet run is treated exactly like N24's raise -- DENY, naming the
        handler, "not judged in time" -- and a non-SAFETY+BLOCKING handler is
        skipped with a context note instead of denied. Deliberately NOT
        `collect_all`-aware: collect_all assumes there is budget left to keep
        evaluating, which is precisely what has run out here.

        Args:
            hook_input: Hook input dictionary to process
            strict_mode: If True, FAIL FAST on handler exceptions (fail-closed).
                        If False, log and continue (fail-open) — except for a
                        SAFETY+BLOCKING handler, which always fails closed.
            collect_all: ``daemon.chain.collect_all_violations`` (Plan 00242
                Phase 3). When True a deny no longer ends the chain either:
                every matching handler runs and the response is ONE merged
                report — the first deny leads, the other denies follow as
                bounded excerpts, the advisories are summarised in a table.
            deadline_seconds: ``daemon.chain.deadline_seconds`` (Plan 00466
                N25). None (the default for every existing caller that does
                not pass it) leaves the chain unbounded, matching the
                pre-existing behaviour. When set, the WHOLE handler loop
                (Plan 00466 N40 m1) runs as ONE dispatched call, on its own
                fresh daemon thread bounded by the shared dispatcher's
                semaphore (Plan 00466 N40 n1: not a thread pool -- see
                ``BoundedDispatcher``), not one dispatch per handler -- measured at
                ~12ms overhead per event from creating up to 69 threads,
                one per PreToolUse handler, even when every one of them is
                fast. A handler that FINISHES (however late) is still
                attributed by name, exactly as before: the per-handler
                deadline check below is a cheap comparison, not a thread,
                and runs regardless. Only a handler that never returns at
                all is now bounded at the WHOLE-CHAIN level instead of
                individually -- see :meth:`_execute_handlers` and the
                "chain: not judged in time" path below.
            max_safety_input_bytes: ``daemon.chain.max_safety_input_bytes``
                (Plan 00466 N34 remedy 3). A SAFETY handler whose bulk-text
                input exceeds this is denied (SAFETY+BLOCKING) or skipped
                (otherwise) BEFORE dispatch is even attempted. None (the
                default) disables this check; ``deadline_seconds`` still
                applies regardless.
            dispatcher: The :class:`BoundedDispatcher` to run the WHOLE
                handler loop on when ``deadline_seconds`` is set. None (the
                default for every real caller) uses the shared,
                process-lifetime pool. Tests that need to control or
                observe pool capacity directly (e.g. saturation) inject
                their own instance instead.
            arrival_time: ``time.perf_counter()`` reading taken when the
                REQUEST arrived (Plan 00466 N40 M1) -- e.g. right after the
                socket read, before executor queueing. ``deadline_seconds``
                is measured from here, not from this call, so time spent
                queued for a worker thread counts against the budget too.
                None (the default, and every caller that predates M1) falls
                back to this call's own start -- unchanged behaviour.
            capacity_exempt: Dispatch without a slot of the shared pool
                (Plan 00533, issue #124), so saturation cannot refuse this
                chain. The controller sets it for the daemon's exact
                recovery command only. The deadline still applies.

        Returns:
            ChainExecutionResult with final result and metadata
        """
        # Resolved once per call (Plan 00466 N40 m1: once per EVENT, not once
        # per handler): the shared, process-lifetime pool by default (Plan
        # 00466 N34), or an injected one for tests that need to control/
        # observe its capacity directly (e.g. saturation).
        active_dispatcher = dispatcher if dispatcher is not None else get_default_dispatcher()
        start_time = time.perf_counter()
        # Deadline comparisons use THIS clock (Plan 00466 N40 M1); execution
        # timing (execution_time_ms below) keeps measuring from `start_time`
        # -- this call's own duration, not time spent queued before it.
        deadline_clock_start = arrival_time if arrival_time is not None else start_time

        # Computed once per call, not per handler (Plan 00466 N34 remedy 3).
        # `_safety_payload_size` is documented never to raise, but this
        # except is a SECOND layer (Plan 00466 n24 security review, B1):
        # anything here this cannot foresee must still fail CLOSED for a
        # chain holding a SAFETY+BLOCKING handler, rather than escape
        # `execute()` entirely and reach the controller's fail-OPEN
        # catch-all (`HookResult.error()`) -- exactly the regression this
        # branch introduced by adding a size measurement OUTSIDE every
        # handler's own try/except in the first place. With no SAFETY+
        # BLOCKING handler registered, there is nothing this cap could have
        # denied anyway, so it degrades to "cap not enforced" instead of
        # failing the whole chain over an unrelated measurement bug.
        payload_size = 0
        size_measurement_error: Exception | None = None
        if max_safety_input_bytes is not None:
            try:
                payload_size = _safety_payload_size(hook_input)
            except Exception as exc:
                size_measurement_error = exc
                logger.exception(
                    "SAFETY input-size measurement crashed; treating as a "
                    "handler-crash-equivalent for any SAFETY+BLOCKING handler"
                )

        if size_measurement_error is not None and any(
            HandlerTag.SAFETY in h.tags and HandlerTag.BLOCKING in h.tags for h in self.handlers
        ):
            crash_result = HookResult.deny(
                reason=(
                    "SYSTEM ERROR: could not measure the SAFETY input-size cap, "
                    "denied for safety "
                    f"({type(size_measurement_error).__name__}: {size_measurement_error})"
                ),
            )
            crash_result.context = [
                f"Size measurement exception: {type(size_measurement_error).__name__}: "
                f"{size_measurement_error}"
            ]
            return ChainExecutionResult(
                result=crash_result,
                execution_time_ms=(time.perf_counter() - start_time) * 1000,
                decisions=[
                    _chain_verdict(
                        DenyCause.INPUT_SIZE_UNMEASURED, type(size_measurement_error).__name__
                    )
                ],
            )

        # One cancellation token per event dispatch (Plan 00466 N40 m2): a
        # straggler that outlives this call's patience can still observe,
        # via `is_dispatch_cancelled()`, that its own verdict is already
        # moot -- see `_execute_handlers` and `dispatch_cancellation`'s own
        # module docstring. Created unconditionally (even on the
        # never-cancelled direct-call paths below) so `_execute_handlers`
        # has one uniform binding story regardless of which path called it.
        cancellation = DispatchCancellation(
            None if deadline_seconds is None else deadline_clock_start + deadline_seconds
        )
        progress = _ChainProgress()

        if deadline_seconds is None:
            # No deadline configured: the original, fully synchronous call --
            # unchanged, and zero bounded-dispatch overhead on what is still
            # every unit test's and every un-configured install's own path.
            return self._execute_handlers(
                hook_input,
                strict_mode,
                collect_all=collect_all,
                deadline_seconds=None,
                deadline_clock_start=deadline_clock_start,
                max_safety_input_bytes=max_safety_input_bytes,
                payload_size=payload_size,
                start_time=start_time,
                cancellation=cancellation,
                progress=progress,
            )

        # Plan 00466 N40 m1: the WHOLE handler loop is ONE dispatched call,
        # not one per handler. The per-handler deadline check inside
        # `_execute_handlers` still runs (it is a cheap comparison, not a
        # thread) and still attributes "not judged in time" to a SPECIFIC
        # handler whenever the loop is still making progress -- every
        # handler that FINISHES, however late, is caught there exactly as
        # before. Only a handler that never returns AT ALL exhausts this
        # OUTER bound instead: at that point nothing is left running that
        # could still say which handler it was, so the response below can
        # only name "chain", not a handler.
        remaining = max(0.0, deadline_seconds - (time.perf_counter() - deadline_clock_start))
        if remaining <= 0.0:
            # Already expired before dispatch was even considered (e.g. a
            # stale `arrival_time`) -- every handler's own pre-loop deadline
            # check inside `_execute_handlers` will see the SAME already-
            # blown deadline from its very first iteration onward, so no
            # handler's matches()/handle() ever actually runs: the whole
            # loop is cheap time comparisons only. Calling it directly
            # (skipping the dispatcher) is both free of thread-creation
            # overhead AND avoids a real race a `timeout=0.0` dispatch would
            # have: whether the freshly-started thread gets scheduled at all
            # before `Future.result(timeout=0.0)` gives up on it.
            return self._execute_handlers(
                hook_input,
                strict_mode,
                collect_all=collect_all,
                deadline_seconds=deadline_seconds,
                deadline_clock_start=deadline_clock_start,
                max_safety_input_bytes=max_safety_input_bytes,
                payload_size=payload_size,
                start_time=start_time,
                cancellation=cancellation,
                progress=progress,
            )
        outcome = active_dispatcher.run(
            lambda: self._execute_handlers(
                hook_input,
                strict_mode,
                collect_all=collect_all,
                deadline_seconds=deadline_seconds,
                deadline_clock_start=deadline_clock_start,
                max_safety_input_bytes=max_safety_input_bytes,
                payload_size=payload_size,
                start_time=start_time,
                cancellation=cancellation,
                progress=progress,
            ),
            timeout=remaining,
            label="chain",
            capacity_exempt=capacity_exempt,
        )
        if isinstance(outcome, ChainExecutionResult):
            return outcome

        # DispatchTimeout or DispatchSaturated: the whole chain did not come
        # back in time. Fail closed (Plan 00466 N24/N25's own principle)
        # whenever this chain holds ANY SAFETY+BLOCKING handler -- there is
        # no way to know from out here whether it was the one still running.
        # Cancel the token FIRST (Plan 00466 N40 m2): the straggler is still
        # running and may still be about to write process-lifetime state
        # (a cached haystack, a disclosure-tracker entry) for a verdict this
        # call is about to discard -- from here on, that write should see
        # itself as already moot.
        cancellation.cancel()
        if isinstance(outcome, DispatchTimeout):
            detail = (
                f"exceeded its {remaining:.2f}s dispatch budget; "
                f"{progress.overrun_clause(self.handlers, time.perf_counter())}"
            )
        elif isinstance(outcome, DispatchSaturated):
            detail = DISPATCH_SATURATED_DETAIL
        else:
            # Plan 00466 N40 n2: an explicit check, not `assert` -- `-O`
            # strips asserts from the production path, which would silently
            # fall through with `detail` unbound instead of failing loudly.
            raise TypeError(
                f"BoundedDispatcher.run() returned an unexpected type: {type(outcome).__name__}"
            )
        execution_time_ms = (time.perf_counter() - start_time) * 1000
        # A stop is never held on a failure to judge it (#800): holding it
        # strands the session on every stop while the chain stays slow, so the
        # stop falls through to the allow below, which names what never ran.
        if self.event_type not in _NEVER_HELD_ON_OVERRUN_EVENTS and any(
            HandlerTag.SAFETY in h.tags and HandlerTag.BLOCKING in h.tags for h in self.handlers
        ):
            logger.warning("Chain not judged in time: %s", detail)
            denied_result = HookResult.deny(reason=f"{NOT_JUDGED_IN_TIME_PREFIX} ({detail})")
            denied_result.context = [f"Chain not judged in time: {detail}"]
            return ChainExecutionResult(
                result=denied_result,
                execution_time_ms=execution_time_ms,
                decisions=[_chain_verdict(DenyCause.NOT_JUDGED_IN_TIME)],
            )
        # No SAFETY+BLOCKING handler is waiting on a verdict, so a handler that
        # already returned has judged its part and its output is still good.
        # Only what was cut off is lost, and the response says so.
        finished = progress.snapshot()
        # Whatever the abandoned thread produces after this point is discarded
        # (it is only logged), so the handlers it never completed are named:
        # their findings reach nobody, and that must not be silent (N289).
        unfinished = ", ".join(h.name for h in finished.unfinished(self.handlers))
        dropped = f"; did not finish: {unfinished} (their output is dropped)" if unfinished else ""
        if not finished.handlers_executed and not finished.accumulated_context:
            allowed_result = HookResult.allow()
            allowed_result.context = [f"Chain skipped: {detail}{dropped}"]
            return ChainExecutionResult(result=allowed_result, execution_time_ms=execution_time_ms)
        finished.accumulated_context.append(
            f"Chain cut short: {detail}; the output of the "
            f"{len(finished.handlers_executed)} handler(s) that finished is kept{dropped}"
        )
        return ChainExecutionResult(
            result=_assemble_final_result(
                finished.leading_result(), finished, collect_all=collect_all
            ),
            handlers_executed=finished.handlers_executed,
            handlers_matched=finished.handlers_matched,
            execution_time_ms=execution_time_ms,
            decided_by=next((name for name, _ in finished.denials), None),
            decisions=finished.decisions,
        )

    def _execute_handlers(
        self,
        hook_input: dict[str, Any],
        strict_mode: bool,
        *,
        collect_all: bool,
        deadline_seconds: float | None,
        deadline_clock_start: float,
        max_safety_input_bytes: int | None,
        payload_size: int,
        start_time: float,
        cancellation: DispatchCancellation,
        progress: _ChainProgress,
    ) -> ChainExecutionResult:
        """Binds ``cancellation`` (Plan 00466 N40 m2) for the duration of
        :meth:`_execute_handlers_body`'s call, on whichever thread calls
        this, so deeply-nested handler code can consult
        ``dispatch_cancellation.is_dispatch_cancelled()`` before a
        state-mutating write with no signature change of its own. Reset in
        a ``finally``: the ``deadline_seconds is None`` direct-call path
        never spawns a new thread, so leaving a stale binding in place
        would leak one dispatch's token into the next request handled by
        the SAME (reused, e.g. asyncio executor) thread.
        """
        ctx_token = bind_dispatch_cancellation(cancellation)
        # The event's cwd, for a shell reader judging a RELATIVE path
        # (Plan 00466 N145): the daemon itself runs from `/`.
        cwd = hook_input.get(HookInputField.CWD)
        cwd_token = bind_event_cwd(cwd if isinstance(cwd, str) else None)
        # The shell helpers every Bash handler calls parse each distinct input
        # once for this event, and forget it when the loop returns (Plan 00652 H5).
        try:
            with request_memo_scope():
                return self._execute_handlers_body(
                    hook_input,
                    strict_mode,
                    collect_all=collect_all,
                    deadline_seconds=deadline_seconds,
                    deadline_clock_start=deadline_clock_start,
                    max_safety_input_bytes=max_safety_input_bytes,
                    payload_size=payload_size,
                    start_time=start_time,
                    progress=progress,
                )
        finally:
            reset_event_cwd(cwd_token)
            reset_dispatch_cancellation(ctx_token)

    def _execute_handlers_body(
        self,
        hook_input: dict[str, Any],
        strict_mode: bool,
        *,
        collect_all: bool,
        deadline_seconds: float | None,
        deadline_clock_start: float,
        max_safety_input_bytes: int | None,
        payload_size: int,
        start_time: float,
        progress: _ChainProgress,
    ) -> ChainExecutionResult:
        """Runs the WHOLE handler loop on whichever thread calls this (Plan
        00466 N40 m1). ``execute()`` above either calls :meth:`_execute_handlers`
        directly (``deadline_seconds is None``) or dispatches it as ONE
        bounded call on its own fresh daemon thread (Plan 00466 N40 n1: not
        a thread pool) -- never one dispatch per handler, which is what this
        method replaces from the pre-m1 design.

        Args:
            hook_input: Hook input dictionary to process.
            strict_mode: See :meth:`execute`.
            collect_all: See :meth:`execute`.
            deadline_seconds: See :meth:`execute`. Still enforced HERE,
                between handlers -- this is a cheap ``time.perf_counter()``
                comparison, not a dispatch, so it costs nothing extra to
                keep doing it inline even though the OUTER per-handler
                dispatch is gone.
            deadline_clock_start: See ``execute()``'s ``arrival_time``.
            max_safety_input_bytes: See :meth:`execute`.
            payload_size: Pre-measured by ``execute()`` (once per call, not
                once per handler).
            start_time: ``execute()``'s own ``time.perf_counter()`` reading,
                threaded through so ``execution_time_ms`` keeps measuring
                this call's own duration, not time spent queued before it.
            progress: Where this run records each handler's outcome as it
                returns, so ``execute()`` can still read them if it abandons
                this run at its budget.

        Returns:
            ChainExecutionResult with final result and metadata.
        """
        accumulated_context = progress.accumulated_context
        handlers_executed = progress.handlers_executed
        handlers_matched = progress.handlers_matched
        executed_handlers: list[Handler] = []
        final_result: HookResult | None = None
        terminated_by: str | None = None
        decided_by: str | None = None
        decisions = progress.decisions
        # Every matched handler's result, in chain order, so the ALLOW-only
        # information fields can be merged onto the winner afterwards.
        matched_results = progress.matched_results
        # Collect-all bookkeeping: every restrictive result and every
        # advisory (non-restrictive result that carried context), in order.
        denials = progress.denials
        advisories = progress.advisories

        def _record_unjudged(handler: "Handler", reason: str, note: str, cause: DenyCause) -> bool:
            """Record a "could not be judged" verdict for ``handler``.

            Shared core for every reason a handler might not get a real
            verdict (Plan 00466 N24/N25/N34): a deadline already gone before
            it was even considered, its own dispatch timing out, the
            dispatch pool being saturated, or its input exceeding the SAFETY
            size cap. A handler tagged both SAFETY and BLOCKING is denied
            with ``reason`` -- exactly like N24's raise, because "no
            verdict" must never read as "allowed". Anything else is skipped
            with ``note`` as a context line; the client's own (much larger)
            timeout is still the true backstop for those.

            Returns:
                True when the chain must stop (a terminal deny was recorded).
            """
            nonlocal final_result, terminated_by, decided_by
            is_safety_blocking = (
                HandlerTag.SAFETY in handler.tags and HandlerTag.BLOCKING in handler.tags
            )
            if is_safety_blocking:
                unjudged_result = HookResult.deny(reason=reason)
                accumulated_context.append(note)
                unjudged_result.add_handler(handler.name)
                unjudged_result.context = list(accumulated_context)
                decisions.append(
                    HandlerVerdict(
                        handler=handler.name,
                        decision=unjudged_result.decision,
                        terminal=handler.terminal,
                        cause=cause,
                    )
                )
                handlers_executed.append(handler.name)
                final_result = unjudged_result
                terminated_by = handler.name
                if decided_by is None:
                    decided_by = handler.name
                return True
            accumulated_context.append(note)
            return False

        def _apply_deadline_exceeded(handler: "Handler", detail: str) -> bool:
            """``_record_unjudged`` for a timing reason (deadline/dispatch)."""
            return _record_unjudged(
                handler,
                reason=f"{handler.name}: not judged in time ({detail})",
                note=(
                    f"Handler {handler.name} not judged in time: {detail}"
                    if (HandlerTag.SAFETY in handler.tags and HandlerTag.BLOCKING in handler.tags)
                    else f"Handler {handler.name} skipped: {detail}"
                ),
                cause=DenyCause.NOT_JUDGED_IN_TIME,
            )

        def _apply_oversized_input(handler: "Handler", payload_size: int, limit: int) -> bool:
            """``_record_unjudged`` for the SAFETY input-size cap (Plan 00466
            N34 remedy 3): defence in depth alongside the deadline -- a huge
            payload can exhaust a handler's OWN budget regardless of how fast
            its per-byte cost is, so this is checked BEFORE any dispatch is
            even attempted, not after a timeout.

            The deny reason names "chain", not ``handler.name`` (Plan 00466
            N40 m5): this check runs before scope/``matches()``, so it fires
            for the FIRST SAFETY+BLOCKING handler in PRIORITY order whether
            or not that handler has anything to do with the tool being
            called -- naming it would misleadingly blame e.g.
            ``prevent-destructive-git`` for an oversized Write.
            """
            detail = f"{payload_size} bytes exceeds the {limit}-byte SAFETY evaluation limit"
            return _record_unjudged(
                handler,
                reason=f"chain: input too large to evaluate safely ({detail})",
                note=(
                    f"Handler {handler.name} input too large to evaluate safely: {detail}"
                    if (HandlerTag.SAFETY in handler.tags and HandlerTag.BLOCKING in handler.tags)
                    else f"Handler {handler.name} skipped: input too large to evaluate safely ({detail})"
                ),
                cause=DenyCause.INPUT_TOO_LARGE,
            )

        def _record_matched_result(handler: "Handler", result: HookResult) -> bool:
            """Post-``handle()`` bookkeeping shared by the direct-call and
            bounded-dispatch paths below. Returns True when the chain must
            stop (a terminal handler produced a decision that ends it).
            """
            nonlocal final_result, decided_by
            logger.debug(
                "Handler %s returned decision=%s, terminal=%s",
                handler.name,
                result.decision,
                handler.terminal,
            )
            if self.context_transform is not None and result.context:
                result.context = self.context_transform(handler, result.context)
            if result.rule is None and is_restrictive(result.decision):
                # Read before any bookkeeping: a raising declaration is then a
                # handler crash like any other (the caller's handler-level
                # catch, which denies for a SAFETY+BLOCKING handler), never a
                # half-recorded match.
                declared = handler.get_rules()
                if len(declared) == 1:
                    result.rule = declared[0].rule_id
            if is_restrictive(result.decision):
                _append_fix_footer(handler, result)
            handlers_executed.append(handler.name)
            executed_handlers.append(handler)
            matched_results.append(result)
            result.add_handler(handler.name)

            # Record THIS handler's own verdict now, before any later
            # handler's laxer/stricter result can change what the eventual
            # merged chain decision looks like (Plan 00209).
            decisions.append(
                HandlerVerdict(
                    handler=handler.name,
                    decision=result.decision,
                    terminal=handler.terminal,
                    rule=result.rule,
                    cause=result.cause,
                )
            )

            restrictive = is_restrictive(result.decision)

            # First restrictive decision wins: it owns the reason shown AND
            # the "To disable:" attribution, so the two can never disagree
            # (Plan 00190 Task 0.5, made deliberate by Plan 00242 Task 3.3).
            # A later, laxer result never overwrites it (Plan 00144
            # regression: plan_qa_edit's deny at priority 44 was lost when
            # markdown_organization's ALLOW landed at priority 50).
            if decided_by is None and restrictive:
                decided_by = handler.name
            accumulated_context.extend(result.context)
            if final_result is None or (restrictive and not is_restrictive(final_result.decision)):
                final_result = result
            if restrictive:
                denials.append((handler.name, result))
            elif result.context:
                advisories.append((handler.name, result))

            # Terminality belongs to the DECISION (Plan 00242): a restrictive
            # result from a terminal handler ends the chain (unless
            # collect-all mode wants every violation); an ALLOW continues
            # unless this event opted in to "approve and stop"
            # (allow_is_final).
            ends_on_restrictive = restrictive and not collect_all
            ends_on_allow = self.allow_is_final and not restrictive
            return bool(handler.terminal and (ends_on_restrictive or ends_on_allow))

        only_handler = probe_only_handler(hook_input)
        for index, handler in enumerate(self.handlers):
            handler_began = time.perf_counter()
            progress.began.append(handler_began)
            progress.current = (index + 1, handler_began)
            if (
                deadline_seconds is not None
                and (time.perf_counter() - deadline_clock_start) >= deadline_seconds
            ):
                # Out of budget before this handler even ran (Plan 00466 N25).
                if _apply_deadline_exceeded(
                    handler, f"chain deadline ({deadline_seconds}s) exceeded"
                ):
                    break
                continue

            if (
                max_safety_input_bytes is not None
                and payload_size > max_safety_input_bytes
                and HandlerTag.SAFETY in handler.tags
            ):
                # Defence in depth (Plan 00466 N34 remedy 3): fail before
                # dispatch is even attempted, not after paying its overhead.
                if _apply_oversized_input(handler, payload_size, max_safety_input_bytes):
                    break
                continue

            # Probe restriction (Plan 00484 G11): `probe --only` runs one handler
            # alone. Only a probe-class source can ask for it.
            if only_handler is not None and handler.config_key != only_handler:
                continue

            try:
                # Scope gate (Plan 00423), BEFORE matches(). A handler the
                # scope refuses is skipped entirely — not matched, not
                # executed, no context, no verdict — because a handler that ran
                # and allowed is not the same as one that never ran: the chain
                # aggregates the former under most-restrictive-wins and the
                # verdict log records it.
                #
                # Here rather than in each handler's matches(): that would be
                # 142 chances to forget one, and a handler that forgets is a
                # handler still nudging subagents, which is the defect this
                # exists to close. It is also the right seam — matches() is the
                # handler's question about the PAYLOAD; whether to consult the
                # handler at all is the registry's question about POLICY.
                if not scope_admits(handler.scope, hook_input):
                    logger.debug(
                        "Handler %s skipped - scope %s excludes this event",
                        handler.name,
                        handler.scope,
                    )
                    continue

                # Autonomy gate (Plan 00498), same seam and same reasoning as
                # the scope gate: a handler that DRIVES work is not consulted
                # at all where the project turned autonomy off for this
                # session's environment. Guards never set the flag.
                if handler.drives_autonomy and not autonomy_allowed(hook_input):
                    logger.debug("Handler %s skipped - autonomy is off here", handler.name)
                    continue

                # A handler's own matches()/handle() call runs DIRECTLY here,
                # on whichever thread is executing this loop (Plan 00466 N40
                # m1) -- never its own dispatched thread. When a deadline is
                # configured, `execute()` above already bounds the WHOLE
                # loop as one dispatched call; a handler slow enough within
                # its own call (secret_file_guard measured at 48.958s on 4
                # MB, Plan 00466 N34's original finding) still exhausts that
                # OUTER bound, just without this loop being able to name
                # which handler it was -- see `execute()`'s
                # "chain: not judged in time" path.
                if handler.matches(hook_input):
                    handlers_matched.append(handler.name)
                    logger.debug("Handler %s matched event", handler.name)
                    result = handler.handle(hook_input)
                    if _record_matched_result(handler, result):
                        terminated_by = handler.name
                        break

            except BaseException as e:
                # BaseException, not Exception (Plan 00466 N40 review 2 mA2):
                # SystemExit and KeyboardInterrupt both inherit from
                # BaseException, not Exception, so `except Exception` let
                # either sail straight through this handler-level catch --
                # and through BoundedDispatcher's own `future.result()`
                # re-raise on the dispatching thread -- killing the whole
                # daemon process instead of denying the one call. A handler
                # that crashed with EITHER has, just as much as one that
                # raised an ordinary exception, not judged the call.
                logger.exception("Handler %s raised exception", handler.name)
                handlers_executed.append(handler.name)

                # A SAFETY+BLOCKING handler that raises has not judged the
                # call at all -- "no match" would be a silent bypass of
                # exactly the guard meant to catch this call (Plan 00466
                # N24 M3/m1). This applies whatever `strict_mode` says,
                # because `strict_mode` is inert in every real install
                # today (N24) and every other SAFETY guard has no per-guard
                # fail-closed wrapper of its own. It also covers a raise
                # from `matches()`, not only `handle()` (m1/m2): both sit
                # inside this same try block.
                is_safety_blocking = (
                    HandlerTag.SAFETY in handler.tags and HandlerTag.BLOCKING in handler.tags
                )

                if strict_mode:
                    # STRICT MODE: FAIL FAST - handler crash = BLOCK operation (fail-closed)
                    crash_reason = (
                        f"SYSTEM ERROR: Handler {handler.name} crashed - blocking for safety"
                    )
                    # An exception that knows its own cause and safe retry says
                    # so in the deny, instead of leaving it to the log.
                    crash_detail = getattr(e, "deny_detail", None)
                    if isinstance(crash_detail, str) and crash_detail:
                        crash_reason += f": {crash_detail}"
                    error_result = HookResult.deny(reason=crash_reason)
                    accumulated_context.append(f"Handler exception: {type(e).__name__}: {e}")
                    error_result.add_handler(handler.name)
                    decisions.append(_crash_verdict(handler, e))

                    # Stop chain immediately - a crash in strict mode is final
                    error_result.context = list(accumulated_context)
                    final_result = error_result
                    terminated_by = handler.name
                    if decided_by is None:
                        decided_by = handler.name
                    break
                elif is_safety_blocking:
                    # Independent of strict_mode: deny with a reason naming
                    # the handler and the underlying error, rather than the
                    # strict-mode "SYSTEM ERROR" wording, so the two paths
                    # stay distinguishable in a verdict log.
                    error_result = HookResult.deny(
                        reason=(
                            f"{handler.name}: evaluation error, denied for safety "
                            f"({type(e).__name__}: {e})"
                        ),
                    )
                    accumulated_context.append(f"Handler exception: {type(e).__name__}: {e}")
                    error_result.add_handler(handler.name)
                    decisions.append(_crash_verdict(handler, e))
                    error_result.context = list(accumulated_context)
                    final_result = error_result
                    terminated_by = handler.name
                    if decided_by is None:
                        decided_by = handler.name
                    break
                else:
                    # NON-STRICT MODE, non-safety handler: fail-open - log
                    # error and continue chain
                    error_context = f"Handler exception: {type(e).__name__}: {e}"
                    accumulated_context.append(error_context)
                    # Continue to next handler

        progress.loop_exited = True
        final_result = _assemble_final_result(final_result, progress, collect_all=collect_all)

        # Post-decision commit (Plan 00242 Phase 2): every handler that ran
        # hears the merged decision, so a rate limiter can roll back a
        # cooldown it spent on a call that ended up denied. The decision is
        # final by now — a crash here is surfaced, never allowed to change it.
        #
        # Skipped entirely once the caller has abandoned this dispatch (Plan
        # 00466 N40 review 2 mA5, extending m2's cancellation signal to this
        # site): a straggler running here is committing side effects for a
        # decision ("not judged in time") the caller already received, which
        # is not `final_result.decision` at all -- exactly the shape m2
        # closed for `matches()`/`handle()`'s own state-mutating writes.
        # Today only `sensitive_content` implements this hook for PreToolUse,
        # and all it does is clear a cache (harmless either way); this closes
        # the gap before a rate-limiter-style handler needs it to be correct.
        if not is_dispatch_cancelled():
            for handler in executed_handlers:
                try:
                    handler.commit_side_effects(hook_input, final_result.decision)
                except BaseException as e:
                    # BaseException for the same reason as the handler loop's
                    # catch above: a SystemExit here would otherwise escape
                    # through the dispatcher and end the daemon process.
                    logger.exception("Handler %s crashed in commit_side_effects", handler.name)
                    final_result.context.append(
                        f"Handler side-effect commit exception in {handler.name}: "
                        f"{type(e).__name__}: {e}"
                    )

        execution_time_ms = (time.perf_counter() - start_time) * 1000

        return ChainExecutionResult(
            result=final_result,
            handlers_executed=handlers_executed,
            handlers_matched=handlers_matched,
            execution_time_ms=execution_time_ms,
            terminated_by=terminated_by,
            decided_by=decided_by,
            decisions=decisions,
        )

    def execute_legacy(self, hook_input: dict[str, Any]) -> HookResult:
        """Execute chain with legacy dict input.

        For backward compatibility with existing code.

        Args:
            hook_input: Raw hook input dictionary

        Returns:
            HookResult from chain execution
        """
        result = self.execute(hook_input)
        return result.result
