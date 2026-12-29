"""AutoContinueStopHandler - True auto-continue without user input.

Intercepts ALL Stop events (except re-entry and AskUserQuestion) and routes
to one of five branches:

1. QA failure: last Bash command was a QA tool and output indicates failure
   -> DENY with "fix failures and continue" message
2. Explicit stop explanation: last assistant message starts with "STOPPING BECAUSE:"
   -> ALLOW (Claude has given a valid reason to stop) — UNLESS the same message
   contains a rhetorical continue/confirmation question ("want me to build X?",
   "should I proceed?"), in which case -> DENY with a hard get-on-with-it block
   (Plan 00146: the prefix must not smuggle "should I continue?" past the
   confirmation guardrail)
2.5. tool_use_error recovery (Plan 00101 Phase 6): last tool_result has
   is_error=true and no STOPPING BECAUSE: was provided
   -> DENY with specific recovery instruction (Read the file + retry)
3. Confirmation question (backwards compat): last message contains a
   confirmation-style question (existing auto-continue behaviour)
   -> DENY with auto-continue instruction
4. Default (requires explanation): everything else
   -> DENY with "explain or use STOPPING BECAUSE: prefix" message
   (only when force_explanation=True, the default)
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, BinaryIO, ClassVar, Protocol

from pydantic import ValidationError

from claude_code_hooks_daemon.config.models import Config
from claude_code_hooks_daemon.constants import (
    HandlerID,
    HandlerTag,
    HookInputField,
    Priority,
    ToolName,
)
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import BlockingResult, Decision, get_data_layer
from claude_code_hooks_daemon.core.focus_mode import focus_reminder
from claude_code_hooks_daemon.core.handler_bases import StopHandlerBase
from claude_code_hooks_daemon.core.handler_scope import HandlerScope
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.core.rule import Rule, RuleFormatter
from claude_code_hooks_daemon.core.transcript_reader import (
    ContentBlock,
    TranscriptMessage,
    TranscriptReader,
)
from claude_code_hooks_daemon.daemon.synthetic_traffic import (
    VERDICT_SYNTHETIC_FIELD,
    event_synthetic_source,
)
from claude_code_hooks_daemon.utils.autonomy import autonomy_verdict
from claude_code_hooks_daemon.utils.config_cache import default_config, load_config_cached
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.goal_ledger import (
    LEDGER_FILENAME,
    GoalLedger,
    resolve_plan_dir,
)
from claude_code_hooks_daemon.utils.hook_registration import claude_code_at_least
from claude_code_hooks_daemon.utils.private_io import make_private_dir, open_private_append
from claude_code_hooks_daemon.utils.retention import cap_log_file
from claude_code_hooks_daemon.utils.session_modes import declared_blocked_entry
from claude_code_hooks_daemon.utils.stand_in_cron import (
    DEFAULT_STAND_IN_DELAY_HOURS,
    STAND_IN_DELAY_OPTION,
    delay_hours_problem,
    previous_awaiting_human_entered_at,
    stand_in_requirement,
    validate_delay_hours,
)
from claude_code_hooks_daemon.utils.stop_hook_helpers import (
    get_transcript_reader,
    has_recent_stop_hook_block,
    is_stop_hook_active,
    recent_stop_hook_block_texts,
    transcript_is_readable,
)
from claude_code_hooks_daemon.utils.team_role_gate import coordinator_advisory_armed
from claude_code_hooks_daemon.utils.teamchat_seat import (
    SeatContext,
    SessionSignals,
    shared_resolver,
)
from claude_code_hooks_daemon.utils.usage_pause_gate import hook_is_usage_paused
from claude_code_hooks_daemon.utils.wind_down import running_background_ids, wind_down_note

if TYPE_CHECKING:
    from claude_code_hooks_daemon.config.models import TeamSeatConfig

logger = logging.getLogger(__name__)


class _SeatResolver(Protocol):
    def resolve(self, signals: SessionSignals) -> SeatContext: ...


def _last_block_is_owner_wait_guard(transcript_path: str | None) -> bool:
    """Whether the LATEST Stop-hook block was owner_wait_stop_guard's (Plan 00636 N1).

    That guard runs first and the chain shows only the first deny, so a re-stop
    after it has not yet met this handler's refusals. Any read fault answers
    False: an unverifiable re-entry stands down, as before.
    """
    try:
        texts = recent_stop_hook_block_texts(transcript_path)
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason="an unreadable block marker cannot be attributed, so the re-entry stands down",
            level=logging.DEBUG,
        )
        return False
    return bool(texts) and RuleID.STOP_OWNER_WAIT_UNBUMPED in texts[-1]


# Plan 00181: stop-events.jsonl is append-only and was never bounded (644 KB
# observed). Cap it after each write; on breach keep the newest half so a busy
# session does not rewrite the whole file on every append.
_STOP_EVENTS_MAX_BYTES = 2 * 1024 * 1024

# Reason constants — named, no magic strings
_CONFIRMATION_CONTINUE_REASON = (
    "AUTO-CONTINUE: Yes, proceed with all remaining work. "
    "Do not ask for confirmation again. "
    "If a command failed, analyse the error, fix the root cause, and retry. "
    "If you are truly stuck and cannot make progress, you may stop and wait "
    "for human guidance. Otherwise, continue automatically without asking."
)

_QA_FAIL_REASON = (
    "AUTO-CONTINUE: QA failures detected. Do NOT stop — fix the failures and continue. "
    "Analyse each failure, fix the root cause, re-run the QA tool, and proceed. "
    "Only stop (with STOPPING BECAUSE: prefix) once all checks pass."
)

_EXPLAIN_OR_CONTINUE_REASON = (
    "You stopped without explaining why. Either:\n"
    "1. Prefix your stop message with STOPPING BECAUSE: followed by a clear reason "
    "(e.g. 'STOPPING BECAUSE: all tasks complete and QA passes'), or\n"
    "2. Use AUTO-CONTINUE to keep working without asking.\n"
    "Do not stop without a reason — continue working or explain why you stopped.\n\n"
    "DO NOT STOP because the context window is getting full. Claude Code's "
    "auto-compact triggers automatically when the context-usage threshold is "
    "crossed and preserves the conversation state for you. Voluntarily stopping "
    "to 'checkpoint' before compaction wastes a turn and delays the user's work. "
    "If you are tempted to stop because context is high, keep working instead — "
    "auto-compact will handle context pressure on its own."
)

_RHETORICAL_CONTINUE_BLOCK_REASON = (
    "HARD BLOCK — rhetorical continue question detected. Your stop message asks a "
    "confirmation question ('should I proceed?', 'want me to build/start X?', "
    "'would you like me to continue?') whose answer is OBVIOUS: yes — continue the "
    "already-planned work NOW. Do not ask. Prefixing the question with "
    "STOPPING BECAUSE: does not make it a valid stop reason; the prefix is for real "
    "stop reasons, not for smuggling 'should I continue?' past the guardrail.\n\n"
    "Resume the next unit of work immediately. Stop again only when the work is "
    "genuinely finished (STOPPING BECAUSE: <real completion>) or when you face a "
    "genuine choice you cannot resolve from context — in that case ask a concrete "
    "either/or question (e.g. via AskUserQuestion with an ASKING BECAUSE: prefix), "
    "never a bare 'shall I keep going?'."
)

_TOOL_ERROR_RECOVERY_REASON = (
    "TOOL ERROR RECOVERY: Your last tool_use returned a tool_use_error and "
    "you stopped without recovering. Do NOT stop after a tool error — "
    "the correct action is to address the cause and retry.\n\n"
    "Common pattern: Edit/Write failed because the file was not read first "
    "(e.g. 'File has not been read yet'). Recovery: Read the file, then "
    "retry the Edit/Write in the same turn.\n\n"
    "Examine the tool_use_error text, address its specific cause, then "
    "retry. Only stop (with STOPPING BECAUSE: prefix) once recovery is "
    "genuinely impossible."
)

# Prefix an assistant message uses to signal an intentional, explained stop.
_STOP_EXPLANATION_PREFIX = "STOPPING BECAUSE:"

# CLOSED TO EXTENSION (Plan 00337 Task 3.4). Do NOT add a pattern here when a
# phrasing is missed -- add nothing, and let the agent use
# _AWAITING_HUMAN_SENTINEL below. Widening does not converge: Plan 00298
# introduced this set, a dogfood miss led Plan 00314 to widen pattern 4, and a
# third phrasing missed anyway and cost four no-op cron ticks. Prose is
# expected to vary while a control signal must be exact, so every natural
# rephrasing is a silent miss and the next one is always one rephrasing away.
# These patterns remain ONLY as a compatibility fallback so no wording that
# works today regresses.
#
# Plan 00298 (widened Plan 00314): narrow "blocked only on human input"
# shapes. Deliberately a short, enumerated set -- NOT a broad "input"
# substring match -- because a stop reason that merely MENTIONS human input
# without being stably blocked on it (e.g. "waiting for human review of this
# PR, but background polling continues") must not arm cron-tick suppression.
# Matched case-insensitively against the resolved current-turn message text.
#
# Plan 00314 widened pattern 4's alternation from (?:owner|user) to
# (?:owner|user|human) -- a real 2026-09-01/02 dogfood stop said "waiting
# only on human input", which pattern 1 already covers exactly, but a
# natural variant like "waiting on human response" fell through both
# pattern 1 (fixed wording, no "response") and the old pattern 4 (missing
# "human"). Pattern 4 now requires "only" like patterns 1/2 (GitHub #149).
# "blocked on human input" (no "only") was
# considered and deliberately NOT added as a NEW pattern: a transient
# mention of being blocked on human input ("blocked on human input for this
# one check, continuing other work") is not the same claim as being blocked
# ONLY on it, and arming suppression on the weaker claim risks silencing a
# cron tick the agent could actually have used.
_HUMAN_BLOCKED_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"blocked only on human input", re.IGNORECASE),
    re.compile(r"blocked only on (?:the )?(?:owner|user)('s)? input", re.IGNORECASE),
    re.compile(r"need(?:s|ed)? user input", re.IGNORECASE),
    # GitHub #149: "only" is required, before ("waiting only on ...") or after
    # ("waiting on ... response only"). Without it, "parked waiting for the
    # owner's decision" beside other live work read as blocked-only-on-human.
    re.compile(
        r"waiting (?:only (?:on|for) (?:the )?(?:owner|user|human)(?:'s)? "
        r"(?:decision|input|response|answer)"
        r"|(?:on|for) (?:the )?(?:owner|user|human)(?:'s)? "
        r"(?:decision|input|response|answer) only\b)",
        re.IGNORECASE,
    ),
)

# Plan 00337 Phase 2: the phrasings get_claude_md() ADVERTISES, and the only
# place it takes them from -- rendering derives from this tuple rather than
# restating the regexes, so the two cannot drift apart the way they did
# between Plan 00298 and Plan 00314. Each entry is verified against
# _HUMAN_BLOCKED_PATTERNS by a unit test, so an example that stops arming the
# marker fails the suite instead of misleading an agent.
_HUMAN_BLOCKED_EXAMPLES: tuple[str, ...] = (
    "blocked only on human input",
    "blocked only on the owner's input",
    "need user input",
    "waiting only on the user's decision",
)

# Plan 00337 Phase 3: the EXPLICIT declaration, and the reason the patterns
# above are now closed to extension. Prose is expected to vary and a control
# signal has to be exact, so matching one with the other does not converge --
# 00298 introduced the patterns, a miss led 00314 to widen pattern 4, and a
# third phrasing missed anyway. A new wording is handled by this sentinel, NOT
# by another round of widening. Spelled lower-case because it is what
# get_claude_md() advertises verbatim; matching is case-insensitive via the
# anchored pattern below, so casing is never a trap for the agent.
#
# NAMED "sentinel" rather than "token", which is what the guidance calls it:
# bandit's B105 reads any `_TOKEN` identifier holding a literal as a hardcoded
# credential, and this is not one. The guidance wording is unaffected.
_AWAITING_HUMAN_SENTINEL = "[awaiting-human]"

# ANCHORED to the declaration position, and that is load-bearing rather than
# tidiness. A first draft matched the token anywhere in the stop text, and a
# stop message REPORTING the feature ("Phase 3 is shipped -- the
# [awaiting-human] token now arms the marker") armed cron suppression on a
# session that was not blocked at all. That is the Plan 00228 failure class --
# a handler matching its own trigger vocabulary in prose ABOUT the trigger --
# and here it fails silently, because the symptom is ticks not arriving.
# `test_handlers_do_not_match_prose.py` cannot cover this: its fixture is a
# Bash tool call, so it is scoped to PreToolUse handlers by construction.
#
# Anchoring after the prefix costs nothing, because that is exactly where
# get_claude_md() tells the agent to put it.
_AWAITING_HUMAN_DECLARATION = re.compile(
    rf"{re.escape(_STOP_EXPLANATION_PREFIX)}\s*{re.escape(_AWAITING_HUMAN_SENTINEL)}",
    re.IGNORECASE,
)

# Plan 00342 Phase 2: spans in which the frozen prose patterns are being CITED
# rather than asserted. The single-quote arm requires a non-word character on
# both sides so an apostrophe never opens a span -- two of the frozen patterns
# contain one (`the owner's input`, `the user's decision`).
_QUOTED_SPAN_RE = re.compile(
    r"`[^`]*`" r'|"[^"]*"' r"|(?<![\w])'[^']*'(?![\w])",
)


def _transcript_size(hook_input: dict[str, Any]) -> int | None:
    """Size of this session's transcript in bytes, or None if unknowable.

    Plan 00337 Task 5.0's turn discriminator. The transcript is append-only,
    so its size is monotonic within a session and O(1) to read -- which makes
    "did anything happen between these two stop records?" arithmetic rather
    than parsing.

    Args:
        hook_input: The Stop event's hook input.

    Returns:
        The byte size, or None when the path is absent, not a string, or does
        not resolve. None is the honest answer for "cannot tell", and the
        caller omits the field rather than recording a misleading zero.
    """
    path = hook_input.get(HookInputField.TRANSCRIPT_PATH)
    if not isinstance(path, str) or not path:
        return None
    try:
        return Path(path).stat().st_size
    except OSError:
        return None


_UNSTATABLE_SIGNATURE = (-1, -1)


def _transcript_signature(transcript_path: str) -> tuple[int, int]:
    """Return ``(size, mtime_ns)`` of the transcript, or ``_UNSTATABLE_SIGNATURE``.

    The freshness poll compares signatures to tell whether the file changed
    since its last parse. A file that cannot be stat-ed has a signature no real
    file has, so it is parsed once, and parsed again the moment it appears.
    """
    try:
        stat = Path(transcript_path).stat()
    except OSError:
        return _UNSTATABLE_SIGNATURE
    return (stat.st_size, stat.st_mtime_ns)


def _quoted_spans(text: str) -> tuple[tuple[int, int], ...]:
    """Character ranges of quoted spans -- backtick, double, or single quoted.

    The single-quote arm is bounded by non-word lookaround on BOTH sides, and
    that is load-bearing rather than defensive: two of the frozen patterns
    contain an apostrophe (``the owner's input``, ``the user's decision``).
    Naive single-quote pairing would read that apostrophe as opening a span and
    swallow the very phrase the pattern exists to match.
    """
    return tuple(match.span() for match in _QUOTED_SPAN_RE.finditer(text))


_FENCE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")
_QUOTED_LINE_RE = re.compile(r"^(?:>|(?: {4}|\t))")


def _declaring_lines(text: str) -> str:
    """The text with fenced blocks, blockquotes and indented blocks removed.

    A stop message can carry a copy-paste block for ANOTHER session whose
    ``STOPPING BECAUSE: [awaiting-human]`` line is that session's declaration,
    not this stop's (N365). Only unfenced, unindented, unquoted lines declare.
    An unterminated fence runs to the end of the text, as in markdown.
    """
    kept: list[str] = []
    fence: str | None = None
    for line in text.splitlines():
        marker = _FENCE_RE.match(line)
        if fence is not None:
            if marker and marker.group(1)[0] == fence[0] and len(marker.group(1)) >= len(fence):
                fence = None
            continue
        if marker:
            fence = marker.group(1)
            continue
        if _QUOTED_LINE_RE.match(line):
            continue
        kept.append(line)
    return "\n".join(kept)


def _declares_human_blocked(text: str) -> bool:
    """Whether a stop declares it is blocked ONLY on the human.

    The token is checked first because it is the supported route. The prose
    patterns remain as a compatibility fallback so no wording that works
    today regresses -- Plan 00337's Non-Goals require that explicitly.

    Plan 00342 Phase 2: a prose pattern matching inside a QUOTED span does not
    count. An agent writing about this subsystem cites the vocabulary, and
    citing it armed cron suppression on a session that was not blocked -- which
    fails SILENTLY, since the symptom is recovery ticks that never arrive.
    Asserting a phrase and quoting one are different acts, and quoting is the
    shape that actually occurred.

    Note this is the OPPOSITE call to `security_antipattern` /
    `sensitive_content`, which deliberately refuse a quoted-span exemption. The
    difference is real: there, quoted text can still EXECUTE, so the exemption
    would be a one-character bypass. Here the text is a message, never a
    program -- nothing it quotes can run.

    The limit is narrower than "prose about the mechanism", deliberately. An
    UNQUOTED description ("the daemon drops a tick when a session is blocked
    only on human input") still arms, because it cannot be told apart lexically
    from "the release is blocked only on human input", which must. That
    difference is semantic, and it is precisely why Plan 00337 added the
    explicit sentinel and closed these patterns to extension.
    """
    text = _declaring_lines(text)
    if _AWAITING_HUMAN_DECLARATION.search(text):
        return True
    quoted = _quoted_spans(text)
    for pattern in _HUMAN_BLOCKED_PATTERNS:
        for match in pattern.finditer(text):
            start, end = match.span()
            if not any(qs <= start and end <= qe for qs, qe in quoted):
                return True
    return False


# Plan 00295 Task 2.8: single prose source for the goal-ledger mechanism.
# STOP_GOAL_LEDGER's Rule.verbose below (the static rule-table teaching text)
# and _GOAL_LEDGER_CHALLENGE_TEMPLATE (the dynamic per-invocation challenge
# naming the live plan numbers) previously hand-authored this explanation
# twice, independently -- a real duplication that could drift apart. Both
# now build from this ONE sentence.
_GOAL_LEDGER_MECHANISM_NOTE = (
    "The /goal slot holds ONE condition (last writer wins), so the daemon "
    "keeps a ledger of every emitted goal, and an unexplained stop is "
    "challenged on behalf of EVERY ledgered plan still In Progress -- not "
    "only the newest /goal condition. Entries retire when their plan "
    "reaches a terminal status or is archived."
)

# SINGLE SOURCE OF TRUTH for get_rules() / the disclosure ladder (Plan 00116,
# Phase 3): one Rule per DENY-branch CONCEPT, not per historical reason
# constant naming quirk. Each rule's ``verbose`` is the corresponding
# original ``_..._REASON`` constant VERBATIM -- this handler's feedback text
# is behaviour-critical, so the first fire of every branch is byte-identical
# to the pre-migration always-on message. Only a REPEAT fire of the SAME
# rule for the SAME agent goes terse; the terse ``fix`` field is written so
# the agent still knows the operative next action (continue, or prefix
# STOPPING BECAUSE:) without the full teaching prose. STOP_GOAL_LEDGER is the
# one exception to "rendered via _render_branch_message": its verbose text is
# reachable only through RuleFormatter.verbose() directly (e.g. explain-rule)
# because the live challenge is ALWAYS rendered via _goal_ledger_challenge()/
# _GOAL_LEDGER_CHALLENGE_TEMPLATE instead -- fully present every fire, never
# governed by the disclosure ladder (see _goal_ledger_challenge's docstring).
_RULE_DEFINITIONS: tuple[tuple[str, str, str, str, str], ...] = (
    (
        RuleID.STOP_QA_FAILURE,
        "Stopping while the last QA tool run's own output indicated failure",
        "QA failures detected in the last QA tool run",
        "Fix the failures, re-run the QA tool, and continue without stopping",
        _QA_FAIL_REASON,
    ),
    (
        RuleID.STOP_TAUTOLOGICAL_QUESTION,
        "Stopping behind a rhetorical continue/confirmation question",
        "The answer is obvious -- yes, continue the already-planned work now",
        "Resume the next unit of work immediately; STOPPING BECAUSE: does not exempt this",
        _RHETORICAL_CONTINUE_BLOCK_REASON,
    ),
    (
        RuleID.STOP_AFTER_TOOL_ERROR,
        "Stopping right after an unresolved tool_use_error",
        "The correct action is to address the cause and retry, not stop",
        "Address the tool_use_error's cause (e.g. Read before Edit/Write) and retry",
        _TOOL_ERROR_RECOVERY_REASON,
    ),
    (
        RuleID.STOP_CONFIRMATION_QUESTION,
        "Stopping to ask an obvious confirmation question",
        "The daemon auto-continues through confirmation-style questions",
        "Proceed with the remaining work; stop with STOPPING BECAUSE: only if truly stuck",
        _CONFIRMATION_CONTINUE_REASON,
    ),
    (
        RuleID.STOP_NO_REASON,
        "Stopping without a STOPPING BECAUSE: explanation",
        "The stop hook enforces intentional stops",
        "Prefix your stop message with STOPPING BECAUSE: <reason>, or keep working",
        _EXPLAIN_OR_CONTINUE_REASON,
    ),
    (
        RuleID.STOP_GOAL_LEDGER,
        "Stopping while ledgered plan(s) are still In Progress",
        "The daemon-side goal ledger owes a goal for EVERY In Progress plan, "
        "not only the newest /goal condition",
        "Continue the listed plan(s), or stop with STOPPING BECAUSE: naming "
        "why each cannot proceed",
        _GOAL_LEDGER_MECHANISM_NOTE
        + " The challenge always names the live plan numbers at fire time.",
    ),
    (
        RuleID.STOP_STAND_IN_MISSING,
        "An [awaiting-human] stop with no one-off stand-in cron scheduled",
        "One open question would halt all work until the owner returns",
        "CronCreate the one-off stand-in with the schedule and prompt in the block message, then stop again",
        "The block message carries the exact schedule and prompt. The stand-in only acts if the "
        "awaiting-human marker is still live when it fires, and it may choose only engineering options.",
    ),
)

# Plan 00276: goal-ledger Stop defence (mechanism explanation shared with
# STOP_GOAL_LEDGER's Rule.verbose above via _GOAL_LEDGER_MECHANISM_NOTE,
# Plan 00295 Task 2.8).
_GOAL_LEDGER_CHALLENGE_TEMPLATE = (
    f"[{RuleID.STOP_GOAL_LEDGER}] GOAL LEDGER (daemon-side): {_GOAL_LEDGER_MECHANISM_NOTE} "
    "Currently owed: Plan(s) {plans}. Continue that work, or stop with "
    "STOPPING BECAUSE: naming why each listed plan cannot proceed."
)

# Verb group shared by the rhetorical-continue confirmation patterns. These are
# "do the next obvious unit of work" verbs — a question built on them ("want me
# to build slice 2 next?") is tautological and must auto-continue. Deliberately
# narrow (no bare "do"/"use") so genuine choice questions ("which of A or B
# should we use?") are never matched.
_CONTINUE_VERBS = (
    r"(?:continue|proceed|start|begin|build|implement|execute|run|launch|"
    r"tackle|keep going|go ahead|move (?:on|forward))"
)

# Turn-freshness threshold. Real Claude Code stamps each transcript entry at
# completion, so a genuine current-turn final assistant message is ~0s old when
# the Stop hook fires, whereas a stale previous-turn tail (whose fresh content
# has not flushed yet) is seconds+ old. A complete tail older than this is
# treated as suspect and triggers a re-read poll for the real current content.
_STALE_TAIL_THRESHOLD_SECONDS = 4.0

# Poll budget used to wait for the current turn's assistant text to flush.
#
# Raised from 6 (0.6s) to 30 (3.0s) on measured evidence, not intuition. On a
# 72 MB session transcript, correlating stop-event denies against the preceding
# transcript entry produced three denials of messages that DID carry
# ``STOPPING BECAUSE:``, at gaps of 892 ms, 903 ms and 1752 ms — all beyond the
# old 600 ms budget. The gap is measured from the entry's recorded timestamp to
# the deny and already contains the hook-fire delay and the poll itself, so the
# real flush lag is longer still.
#
# Widening this is close to free: ``_resolve_current_turn_message`` returns
# immediately when the tail is complete and fresh, so the budget is spent ONLY
# when the text is not yet readable — precisely when waiting is correct. The
# cost falls on genuinely unexplained stops, which wait longer before being
# denied, and the forwarder's whole socket budget is 30s, so this stays an
# order of magnitude inside the ceiling that Plan 00177 was about.
#
# Pinned against the measurements by tests/unit/handlers/stop/test_stop_poll_budget.py.
#: The Stop payload field holding the turn's final assistant message (#948).
_PAYLOAD_MESSAGE_FIELD = "last_assistant_message"


#: Before this Claude Code, a Stop payload's last_assistant_message could hold an EARLIER
#: turn's reply (Plan 00474's v3.80.0 changelog review), so it is not trusted there.
_MIN_CLAUDE_CODE_FOR_PAYLOAD_MESSAGE = "2.1.339"
#: The writing client's version stamp is searched from the transcript's end, a block at a time,
#: since entries without one can be long, and no further back than the second number.
_VERSION_BLOCK_BYTES = 65_536
_VERSION_SEARCH_BYTES = 4 * 1024 * 1024
#: A stamp may lie on the edge of two blocks: this much of the later one is searched again.
_VERSION_OVERLAP_BYTES = 128
#: A transcript entry's ``"version": "x.y.z"`` key; a string value's own quotes are escaped.
_VERSION_STAMP = re.compile(r'"version"\s*:\s*"([0-9]+\.[0-9]+\.[0-9]+)"')


def _text_has_stop_prefix(text: str) -> bool:
    """Whether any line of ``text`` starts with the STOPPING BECAUSE: prefix."""
    return any(line.lstrip().startswith(_STOP_EXPLANATION_PREFIX) for line in text.splitlines())


def _last_version_stamp(handle: BinaryIO) -> str | None:
    """The version on the last stamped entry of the open transcript, or None."""
    end = handle.seek(0, os.SEEK_END)
    limit = max(0, end - _VERSION_SEARCH_BYTES)
    later = b""
    while end > limit:
        start = max(limit, end - _VERSION_BLOCK_BYTES)
        handle.seek(start)
        block = handle.read(end - start)
        text = (block + later).decode("utf-8", errors="replace")
        for line in reversed(text.splitlines()):
            stamp = _VERSION_STAMP.search(line)
            if stamp is not None:
                return stamp.group(1)
        later = block[:_VERSION_OVERLAP_BYTES]
        end = start
    return None


def _session_claude_code_version(transcript_path: object) -> str | None:
    """The ``version`` Claude Code stamped on the transcript's last stamped entry, or None.

    That is the client running this session, which may differ from the ``claude`` on
    PATH. No more than the file's last :data:`_VERSION_SEARCH_BYTES` are read.
    """
    if not isinstance(transcript_path, str) or not transcript_path:
        return None
    try:
        with open(transcript_path, "rb") as handle:
            return _last_version_stamp(handle)
    except OSError as error:
        log_and_continue(
            logger,
            error,
            reason="an unreadable transcript leaves the client version unknown, which keeps "
            "the payload untrusted and the transcript route in charge: the stricter outcome",
            level=logging.INFO,
        )
    return None


def _payload_message(hook_input: dict[str, Any]) -> str | None:
    """The Stop payload's last_assistant_message, when it can be trusted as this turn's.

    It must be a non-empty string, and the session's Claude Code (read from the
    transcript's version stamp) must be one that hands only this turn's reply.
    An unknown version counts as older, which keeps the transcript route.
    """
    payload = hook_input.get(_PAYLOAD_MESSAGE_FIELD)
    if not isinstance(payload, str) or not payload.strip():
        return None
    version = _session_claude_code_version(hook_input.get(HookInputField.TRANSCRIPT_PATH))
    if claude_code_at_least(version, _MIN_CLAUDE_CODE_FOR_PAYLOAD_MESSAGE) is not True:
        return None
    return payload


def _route_metadata(hook_input: dict[str, Any]) -> dict[str, Any]:
    """Which route judged this stop, and the shape of the payload's prefix (#948).

    Metadata only, never message text: whether the payload carried a message, the
    client version the transcript tail names, whether that made the payload the
    authority (``route``), and whether the prefix starts a line (what the check
    accepts) or only appears somewhere (a formatting mismatch). Recomputed from
    ``hook_input`` so every log call site gets it without threading state through
    a handler instance that threads share. ``route`` asks :func:`_payload_message`
    itself, the judge's own decision, so the log cannot drift from it.
    """
    raw = hook_input.get(_PAYLOAD_MESSAGE_FIELD)
    present = isinstance(raw, str) and bool(raw.strip())
    version = _session_claude_code_version(hook_input.get(HookInputField.TRANSCRIPT_PATH))
    metadata: dict[str, Any] = {
        "payload_present": present,
        "route": "payload" if _payload_message(hook_input) is not None else "transcript",
    }
    if version is not None:
        metadata["client_version"] = version
    if present and isinstance(raw, str):
        metadata["payload_prefix_line"] = _text_has_stop_prefix(raw)
        metadata["payload_prefix_anywhere"] = _STOP_EXPLANATION_PREFIX in raw
    return metadata


_HAS_EXPLANATION_RETRY_ATTEMPTS = 30
_HAS_EXPLANATION_RETRY_DELAY_SECONDS = 0.1


def _parse_iso_timestamp(value: object) -> datetime | None:
    """Parse an ISO-8601 transcript timestamp into a tz-aware datetime.

    Accepts a trailing ``Z`` (UTC designator) and explicit offsets. Returns
    None for missing/non-string/unparseable values. A tz-naive timestamp is
    assumed to be UTC (never left naive) so age arithmetic is always valid.
    """
    if not isinstance(value, str) or not value:
        return None
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    parsed: datetime | None = None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        # A malformed timestamp means "age unknown", a documented outcome that
        # also turns the staleness check off for this message -- so it is
        # said at WARNING, where a transcript format change would show.
        log_and_continue(
            logger,
            exc,
            reason="a malformed transcript timestamp means 'age unknown', a documented outcome that turns the staleness check off for this message; the WARNING shows a transcript format change",
        )
        parsed = None
    if parsed is None:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _message_age_seconds(msg: TranscriptMessage, now: datetime) -> float | None:
    """Return how many seconds ago ``msg`` was written, or None if unknowable.

    Reads the entry-level ``timestamp`` (present in real Claude Code
    transcripts, absent in synthetic/legacy ones). None means "cannot judge
    staleness"; callers treat that as not-stale for backward compatibility.
    """
    raw = msg.raw or {}
    written = _parse_iso_timestamp(raw.get("timestamp"))
    if written is None:
        return None
    return (now - written).total_seconds()


def _message_has_text(msg: TranscriptMessage) -> bool:
    """Return True if the message carries any text content."""
    return bool(msg.content) or any(
        block.block_type == "text" and block.text for block in msg.content_blocks
    )


def _transcript_last_is_assistant(reader: TranscriptReader) -> bool:
    """Return True if the most recent message in the transcript is from assistant."""
    messages = reader.get_messages()
    return bool(messages) and messages[-1].role == "assistant"


class AutoContinueStopHandler(StopHandlerBase):
    """Intercept Stop events and enforce explicit stop reasons or auto-continue.

    This handler intercepts Stop events, reads the transcript to detect
    if Claude's last message was a confirmation question, and blocks
    the stop with an auto-continue instruction. No user input required.

    Critical: Checks stop_hook_active to prevent infinite loops.
    """

    # Confirmation patterns that indicate Claude is asking to continue.
    # Built on the shared _CONTINUE_VERBS group so every asker form ("should
    # I", "want me to", "would you like me to", ...) covers the same verb set
    # — the Plan 00146 dogfooding misses were "want me to build/start X?",
    # which the old per-pattern verb lists did not include.
    CONFIRMATION_PATTERNS: ClassVar[list[str]] = [
        rf"would you like me to {_CONTINUE_VERBS}",
        rf"would you like to {_CONTINUE_VERBS}",
        rf"should I {_CONTINUE_VERBS}",
        rf"shall I {_CONTINUE_VERBS}",
        rf"(?:do you )?want me to {_CONTINUE_VERBS}",
        # "may I"/"can I" followed by a verb and an inline code span ("May I
        # run `cmd`?") asks for authority to run a named command, which is a
        # genuine owner question, not a request to continue.
        rf"may I {_CONTINUE_VERBS}\b(?!\s*`)",
        rf"can I {_CONTINUE_VERBS}\b(?!\s*`)",
        rf"ready (?:for me )?to {_CONTINUE_VERBS}",
        rf"shall we {_CONTINUE_VERBS}",
        r"continue with (?:batch|phase|step)",
        r"would you like.+(?:batch|phase|step)",
        r"shall I proceed.+(?:batch|phase|step)",
        # Patterns ported from php-qa-ci (Phase 2 integration)
        r"let me know if you.*(?:continue|proceed)",
        rf"let me know if you (?:want|would like) me to {_CONTINUE_VERBS}",
        r"if you'd like.*(?:continue|proceed)",
        r"i can (?:continue|proceed) with",
    ]

    # Error-question patterns — Claude asking what to do about an error.
    # Only matched when continue_on_errors is True.
    ERROR_QUESTION_PATTERNS: ClassVar[list[str]] = [
        r"what would you like me to do",
        r"how should I (?:handle|proceed|fix)",
        r"what do you (?:think|suggest|prefer)",
    ]

    # Patterns that indicate an error or problem — used to gate auto-continue
    # when continue_on_errors is False.
    ERROR_PATTERNS: ClassVar[list[str]] = [
        r"error:",
        r"failed:",
        r"what would you like me to do",
        r"how should I (?:handle|proceed|fix)",
        r"what do you (?:think|suggest|prefer)",
    ]

    # QA tool command patterns — used to detect QA tool runs in Bash history
    _QA_TOOL_PATTERNS: ClassVar[tuple[str, ...]] = (
        "pytest",
        "ruff",
        "mypy",
        "bandit",
        "shellcheck",
        "./scripts/qa/",
        "npm test",
        "npm run test",
        "php artisan test",
        "phpunit",
        "go test",
        "cargo test",
        "bundle exec rspec",
        "./gradlew test",
    )

    # Anchored / structured failure signals in QA tool output.
    #
    # Each entry is a regex matched (case-sensitive unless the pattern says
    # otherwise) against the QA tool's OWN result text. Bare substrings like
    # "failure"/"failing"/" fail" are deliberately NOT used: verbose passing
    # output routinely contains them (e.g. a passing test named
    # "test_failure_recovery PASSED" contains "failure"), which previously
    # misclassified a fully-passing run as a failure and DENY-looped the agent.
    # We only match structured signals that genuinely denote failure.
    _QA_FAILURE_PATTERNS: ClassVar[tuple[str, ...]] = (
        r"\b[1-9]\d* failed\b",  # pytest "N failed" (N >= 1)
        r"\b[1-9]\d* errors?\b",  # mypy/ruff "N error(s)" (N >= 1)
        r"==+ FAILURES ==+",  # pytest failures banner
        r"==+ ERRORS ==+",  # pytest errors banner
        r"^FAILED\b",  # pytest per-test FAILED line (line-anchored)
        r"^ERROR\b",  # pytest per-test ERROR line (line-anchored)
        r":\s*FAILED\b",  # QA summary "Check : FAILED"
        r"Overall Status\s*:\s*FAILED",  # run_all.sh overall status
        r"\bno tests ran\b",  # pytest collected nothing
        r"\bpassed=0\b",  # zero tests passed
        r"^\s*--- FAIL:",  # go test per-test failure (subtests are indented)
        r"^FAIL\b",  # go test "FAIL" summary and "FAIL\t<pkg>\t<time>" lines
    )

    def __init__(self) -> None:
        """Initialize the auto-continue stop handler."""
        super().__init__(
            handler_id=HandlerID.AUTO_CONTINUE_STOP,
            priority=Priority.AUTO_CONTINUE_STOP,
            terminal=True,
            # Issue #40's reported harm verbatim: a finished SUBAGENT was told
            # to continue every In Progress plan in the COORDINATOR's goal
            # ledger, none of which was its assignment. The ledger is the
            # coordinator's, so the nudge is too (Plan 00423).
            scope=HandlerScope.MAIN,
            tags=[
                HandlerTag.WORKFLOW,
                HandlerTag.AUTOMATION,
                HandlerTag.YOLO_MODE,
                HandlerTag.TERMINAL,
                # Plan 00276: the PLANNING tag opts this handler into the
                # registry's plan_workflow injection, so the goal-ledger
                # consult resolves the CONFIGURED plan directory rather than
                # hardcoding the default.
                HandlerTag.PLANNING,
            ],
        )
        # Config flags — declared and initialised here so mypy can verify them
        # and a typo in a config setter surfaces as a normal attribute rather
        # than silently falling back to a getattr default (fail-fast).
        self._continue_on_errors: bool = True
        self._force_explanation: bool = True
        # Injected by the registry for planning-tagged handlers
        # (plan_workflow.directory); None falls back to the config default.
        self._track_plans_in_project: str | None = None
        # One Rule per DENY-branch concept (Plan 00116), built once from the
        # single source-of-truth _RULE_DEFINITIONS mapping.
        self._rules: tuple[Rule, ...] = tuple(
            Rule(rule_id=rule_id, blocked=blocked, why=why, fix=fix, verbose=verbose)
            for rule_id, blocked, why, fix, verbose in _RULE_DEFINITIONS
        )
        self._rules_by_id: dict[str, Rule] = {rule.rule_id: rule for rule in self._rules}
        self._formatter = RuleFormatter()
        # Plan 00470 Task 5.2: hours until the one-off stand-in cron an
        # `[awaiting-human]` stop must schedule (option `stand_in_delay_hours`).
        self.__stand_in_delay_hours: float = DEFAULT_STAND_IN_DELAY_HOURS
        # Injectable config source (tests substitute a fixed Config).
        self._config_loader: Callable[[], Config] = self._default_config_loader
        # Plan 00636 Task 2.4: the coordinator gate for the wind-down note.
        # Injected by the registry from the top-level ``team_seat:`` block.
        self._team_seat: TeamSeatConfig | None = None
        self._resolver: _SeatResolver | None = None

    @property
    def _stand_in_delay_hours(self) -> float:
        return self.__stand_in_delay_hours

    @_stand_in_delay_hours.setter
    def _stand_in_delay_hours(self, value: object) -> None:
        """Validate at config load: a delay that cannot work must not be silent."""
        self.__stand_in_delay_hours = validate_delay_hours(value)

    @staticmethod
    def validate_options(options: Mapping[str, Any]) -> dict[str, str]:
        """The configured options this handler refuses, keyed by option name.

        Read by ``register_all`` before any value is applied, so a bad
        ``stand_in_delay_hours`` is reported at session start while the handler
        stays registered on its default, instead of the setter's error dropping
        the whole handler.
        """
        problems: dict[str, str] = {}
        if STAND_IN_DELAY_OPTION in options:
            problem = delay_hours_problem(options[STAND_IN_DELAY_OPTION])
            if problem is not None:
                problems[STAND_IN_DELAY_OPTION] = problem
        return problems

    def _default_config_loader(self) -> Config:
        """The project's daemon config; defaults (stand-in off) when unloadable."""
        try:
            return load_config_cached(
                ProjectContext.project_root() / ".claude" / "hooks-daemon.yaml"
            )
        except (RuntimeError, ValidationError, OSError, ValueError) as exc:
            logger.debug("auto_continue_stop: cannot load config: %s", exc)
            return default_config()

    def _stand_in_block(
        self, hook_input: dict[str, Any], *, previous_entered_at: float | None
    ) -> BlockingResult | None:
        """The block for an awaiting-human stop that left no stand-in cron.

        Gated on the same ``persistent_crons.enabled`` master switch as the
        declared-cron enforcers, so a project that has not opted into session
        crons is never told to create one. Silent too where the project's
        ``autonomy:`` config turns autonomy off for this session (Plan 00498),
        and under focus. A BLOCKED mode does not silence it: this very stop
        enters awaiting-human, and the stand-in is what answers it (Plan 00501).
        """
        verdict = stand_in_requirement(
            hook_input,
            config=self._config_loader(),
            delay_hours=self._stand_in_delay_hours,
            previous_entered_at=previous_entered_at,
        )
        if verdict is None:
            return None
        return verdict.under_rule(self._rules_by_id[RuleID.STOP_STAND_IN_MISSING])

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """Return True for all Stop events unless re-entry or AskUserQuestion.

        The routing logic (QA failure, stop explanation, confirmation question,
        force explanation) lives entirely in handle(). matches() is a broad
        gate that only excludes:
          - Re-entry loops (stop_hook_active=True)
          - AskUserQuestion tool use (user must see and answer the question)

        Args:
            hook_input: Hook input with transcript_path and stop_hook_active

        Returns:
            False for re-entry, AskUserQuestion, or a session paused on its usage
            ceiling (Plan 00479); True for everything else
        """
        # A usage-paused session must be ALLOWED to stop: continuing would spend
        # the usage the pause exists to protect, and the pause's own Stop gate
        # (usage_pause_stop_gate) is the only handler with a say on that stop.
        if hook_is_usage_paused(hook_input):
            logger.debug("auto_continue_stop: session is usage-paused, standing down")
            return False

        # Discriminate genuine re-entry from silent-stop bug:
        # - Genuine re-entry: stop_hook_active=True AND a prior Stop block marker
        #   exists in the transcript tail (Claude Code re-fired Stop after we
        #   denied) — skip to avoid an infinite loop.
        # - Silent-stop bug: stop_hook_active=True but NO prior block marker in a
        #   transcript we CAN read — Claude Code spuriously set the flag after a
        #   tool error or empty turn. Treat as a normal Stop and run the routing.
        # - Unverifiable re-entry: stop_hook_active=True and the transcript cannot
        #   be read (N411). Stand down: Claude Code overrides the 8th consecutive
        #   Stop-hook block, and treating each unverifiable re-entry as fresh
        #   would block every time up to that cap.
        if is_stop_hook_active(hook_input):
            transcript_path = hook_input.get(HookInputField.TRANSCRIPT_PATH)
            if not transcript_is_readable(transcript_path):
                logger.info(
                    "stop_hook_active=true and the transcript cannot be read - "
                    "standing down (cannot verify, will not re-block)"
                )
                return False
            if has_recent_stop_hook_block(transcript_path):
                if not _last_block_is_owner_wait_guard(transcript_path):
                    logger.debug(
                        "Stop hook re-entry confirmed by transcript block marker - skipping"
                    )
                    return False
                # Plan 00636 N1: the chain showed only owner_wait_stop_guard's
                # deny, so this handler's own refusal was never seen. Judge the
                # re-stop afresh; its own deny is the next marker, so it never loops.
                logger.info(
                    "stop_hook_active=true after owner_wait_stop_guard's deny - "
                    "treating as fresh Stop event"
                )
            logger.info(
                "stop_hook_active=true but no prior block marker — silent-stop bug,"
                " treating as fresh Stop event"
            )

        # Check AskUserQuestion — user must answer, not auto-continue
        reader = get_transcript_reader(hook_input)
        if reader and reader.last_assistant_used_tool(ToolName.ASK_USER_QUESTION):
            logger.info("AskUserQuestion detected - user must answer, not auto-continuing")
            return False

        return True

    def handle(self, hook_input: dict[str, Any]) -> BlockingResult:
        """Route to the appropriate auto-continue branch.

        Branch 1 - QA failure:
            Last Bash was a QA tool AND result indicates failure -> DENY fix msg.
        Branch 2 - Explicit stop explanation:
            Last assistant text starts with "STOPPING BECAUSE:" -> ALLOW,
            unless the same message asks a rhetorical continue question
            -> DENY hard block (Plan 00146).
        Branch 2.5 - tool_use_error recovery (Plan 00101 Phase 6):
            Last tool_result has is_error=true and no STOPPING BECAUSE: was
            given -> DENY with specific recovery instruction (Read + retry).
        Branch 3 - Confirmation question (backwards compat):
            Text contains a continuation question -> DENY auto-continue msg.
        Branch 4 - Default (requires explanation):
            Everything else -> DENY explain-or-continue msg
            (only when force_explanation=True, the default).

        Args:
            hook_input: Hook input with transcript_path

        Returns:
            BlockingResult with DENY or ALLOW decision
        """
        reader = get_transcript_reader(hook_input)

        # Branch 1: QA failure
        if reader and self._is_qa_failure(reader):
            logger.info("QA failure detected - instructing Claude to fix and continue")
            reason = self._render_branch_message(RuleID.STOP_QA_FAILURE, hook_input)
            result = BlockingResult(
                decision=Decision.DENY, reason=reason, rule=RuleID.STOP_QA_FAILURE
            )
            self._log_stop_event(hook_input, Decision.DENY, reason)
            return result

        # Branch 2: Explicit stop explanation.
        # Plan 00146: the confirmation-question check runs FIRST on the same
        # freshness-resolved current-turn message — a rhetorical "want me to
        # build slice 2 next?" must be denied even when prefixed STOPPING
        # BECAUSE:. Previously this branch ALLOWed on the prefix alone, so the
        # prefix acted as a bypass of the auto-continue guardrail.
        # #948: the payload's last_assistant_message is read before the transcript.
        # Read once: the version stamp costs a transcript tail read, and branch 3 needs it too.
        payload = _payload_message(hook_input)
        text = self._current_turn_explanation(reader, payload)
        if text is not None:
            asked = self._strip_mentioned_spans(text)
            if self._contains_confirmation_pattern(asked) and "?" in asked:
                logger.info(
                    "Rhetorical continue question inside STOPPING BECAUSE: stop - hard-blocking"
                )
                reason = self._render_branch_message(RuleID.STOP_TAUTOLOGICAL_QUESTION, hook_input)
                result = BlockingResult(
                    decision=Decision.DENY,
                    reason=reason,
                    rule=RuleID.STOP_TAUTOLOGICAL_QUESTION,
                )
                self._log_stop_event(hook_input, Decision.DENY, reason)
                return result
            logger.info("STOPPING BECAUSE: prefix detected - allowing stop")
            # Read BEFORE the marker is written: the write replaces the entry. Only a
            # stop that declares awaiting-human writes one, so only it needs the read.
            previous_entered_at = (
                previous_awaiting_human_entered_at(hook_input)
                if _declares_human_blocked(text)
                else None
            )
            marker_written = self._maybe_record_human_blocked_marker(hook_input, text)
            if marker_written:
                stand_in = self._stand_in_block(hook_input, previous_entered_at=previous_entered_at)
                if stand_in is not None:
                    self._log_stop_event(hook_input, Decision.DENY, stand_in.reason or "")
                    return stand_in
            result = BlockingResult(decision=Decision.ALLOW)
            self._log_stop_event(hook_input, Decision.ALLOW, "", marker_written=marker_written)
            return result

        # Branch 2.5: tool_use_error recovery (Plan 00101 Phase 6)
        # Last tool_result has is_error=true and the agent did NOT explain.
        # Emit a specific recovery instruction (Read + retry) instead of the
        # generic explain-or-continue default. Branch 2 wins if STOPPING
        # BECAUSE: was provided, so this only fires on a genuine silent
        # stop after a tool error.
        if reader and reader.last_tool_result_was_error():
            logger.info("tool_use_error detected with no recovery - emitting recovery reason")
            reason = self._render_branch_message(RuleID.STOP_AFTER_TOOL_ERROR, hook_input)
            result = BlockingResult(
                decision=Decision.DENY, reason=reason, rule=RuleID.STOP_AFTER_TOOL_ERROR
            )
            self._log_stop_event(hook_input, Decision.DENY, reason)
            return result

        # Branch 3: Confirmation question (backwards compat)
        # Reload reader — the original from handle() entry may be stale.
        # Branch 2's retry logic reloads internally but doesn't propagate back.
        # By this point the transcript is more likely to have been flushed.
        reader = get_transcript_reader(hook_input)
        if payload is not None or reader:
            last_message = (
                payload
                if payload is not None
                else (reader.get_last_assistant_text() if reader else "")
            )
            if last_message:
                continue_on_errors = self._continue_on_errors
                has_error = self._contains_error_pattern(last_message)

                is_confirmation = False
                if not (has_error and not continue_on_errors):
                    is_confirmation = self._contains_confirmation_pattern(last_message)
                    if not is_confirmation and has_error and continue_on_errors:
                        is_confirmation = self._contains_error_question_pattern(last_message)

                if is_confirmation and "?" in last_message:
                    logger.info("Confirmation question detected - will auto-continue")
                    reason = self._render_branch_message(
                        RuleID.STOP_CONFIRMATION_QUESTION, hook_input
                    )
                    result = BlockingResult(
                        decision=Decision.DENY,
                        reason=reason,
                        rule=RuleID.STOP_CONFIRMATION_QUESTION,
                    )
                    self._log_stop_event(hook_input, Decision.DENY, reason)
                    return result

        # Branch 4: Default - require explanation or force continue
        force_explanation = self._force_explanation
        if force_explanation:
            logger.info("No stop explanation provided - requiring STOPPING BECAUSE: or continue")
            reason = self._render_branch_message(RuleID.STOP_NO_REASON, hook_input)
            # The goal-ledger challenge names specific live plan numbers, so it
            # is dynamic per-invocation content (like a QA-gate finding) and
            # stays FULLY present every fire -- never governed by the
            # disclosure ladder that terses the surrounding teaching prose.
            challenge = self._goal_ledger_challenge(hook_input)
            if challenge is not None:
                reason = f"{reason}\n\n{challenge}"
            wind_down = self._wind_down_note(hook_input)
            if wind_down is not None:
                reason = f"{reason}\n\n{wind_down}"
            result = BlockingResult(
                decision=Decision.DENY, reason=reason, rule=RuleID.STOP_NO_REASON
            )
            self._log_stop_event(hook_input, Decision.DENY, reason)
            return result

        # force_explanation=False: allow stop without explanation
        logger.info("force_explanation=False - allowing stop without explanation")
        result = BlockingResult(decision=Decision.ALLOW)
        self._log_stop_event(hook_input, Decision.ALLOW, "")
        return result

    def _seat_resolver(self) -> _SeatResolver:
        return self._resolver if self._resolver is not None else shared_resolver(self._team_seat)

    def _coordinator_armed(self, hook_input: dict[str, Any]) -> bool:
        try:
            signals = SessionSignals.from_hook_input(hook_input)
            if not signals.runtime:
                return False  # no team runtime: a seatless session must see no change
            return coordinator_advisory_armed(hook_input, self._seat_resolver().resolve(signals))
        except Exception as exc:  # the seat probe is a boundary; the note only adds text
            log_and_continue(
                logger,
                exc,
                reason="auto_continue_stop could not read the seat, so the wind-down note counts as armed: it only adds text to a refusal already being given",
                level=logging.WARNING,
            )
            return True

    def _wind_down_note(self, hook_input: dict[str, Any]) -> str | None:
        """The s8 wind-down note for a coordinator's no-reason stop around running agents.

        Plan 00636 Task 2.4, advise-only. Appended to the existing refusal and
        never given on its own: a Stop ALLOW carrying context makes Claude Code
        continue the turn, so a standalone advisory would itself cost a failed
        stop. The seat probe runs only when the payload reports a running task.
        """
        running = running_background_ids(hook_input)
        if running is None or not self._coordinator_armed(hook_input):
            return None
        return wind_down_note(running)

    def _render_branch_message(self, rule_id: str, hook_input: dict[str, Any]) -> str:
        """Verbose-first/terse-after DENY message for one of the branch rules.

        Callers pass one of the FIVE control-flow-branch rule IDs (QA
        failure, tautological question, tool-error recovery, confirmation
        question, no-reason-given) -- never STOP_GOAL_LEDGER, the sixth of
        the six ``_RULE_DEFINITIONS`` entries: its challenge is always fully
        present via ``_goal_ledger_challenge()``/``_GOAL_LEDGER_CHALLENGE_TEMPLATE``
        instead, appended onto Branch 4's message rather than replacing it,
        and deliberately never governed by this disclosure ladder.

        Verbosity is decided per (transcript_path, rule_id) via the shared
        DisclosureTracker (Plan 00116, Decision G): the first fire of a rule
        for a given agent is verbose (the original reason text, verbatim);
        subsequent fires of the SAME rule for the SAME agent are terse. An
        event with no transcript_path fails toward verbose every time.
        """
        rule = self._rules_by_id[rule_id]
        transcript_path = hook_input.get(HookInputField.TRANSCRIPT_PATH)
        tracker = get_data_layer().disclosure

        if transcript_path and tracker.was_disclosed(transcript_path, rule_id):
            return self._formatter.terse(rule)
        if transcript_path:
            tracker.mark_disclosed(transcript_path, rule_id)
        return self._formatter.verbose(rule)

    def _goal_ledger_challenge(self, hook_input: dict[str, Any]) -> str | None:
        """Return a challenge naming every still-live ledgered goal, or None.

        A focused session gets the one-line focus reminder instead, in every
        environment (Plan 00501 Task 3.2): the human named one task, so other
        plans are out of scope and listing them would push against that.

        None, without consulting the ledger, where the project's ``autonomy:``
        config turns autonomy off for this session: a challenge on behalf of
        other plans is exactly the push towards unrequested work it exists to
        prevent (Plan 00498).

        Plan 00276: the upstream /goal slot holds one condition (last writer
        wins), so this consults the daemon-side goal ledger and names EVERY
        ledgered plan still In Progress — including displaced ones the /goal
        slot has forgotten. Fail-open: any failure (no project context,
        unreadable ledger) returns None and the default reason stands.
        """
        autonomy = autonomy_verdict(hook_input)
        focus_task = autonomy.session.focus_task
        if focus_task is not None:
            return focus_reminder(focus_task)
        if not autonomy.allowed:
            return None
        try:
            ledger_path = ProjectContext.daemon_untracked_dir() / LEDGER_FILENAME
            plan_dir = resolve_plan_dir(ProjectContext.project_root(), self._track_plans_in_project)
        except RuntimeError as e:
            log_and_continue(
                logger,
                e,
                reason="without a project context there is no goal ledger to consult (None), so the stop proceeds on its other signals",
            )
            return None
        live = GoalLedger(ledger_path).live_plan_numbers(plan_dir)
        if not live:
            return None
        return _GOAL_LEDGER_CHALLENGE_TEMPLATE.format(plans=", ".join(live))

    def _maybe_record_human_blocked_marker(
        self, hook_input: dict[str, Any], text: str
    ) -> bool | None:
        """Enter the declared awaiting-human mode when ``text`` matches a
        narrow 'blocked only on human input' shape (Plan 00298, now the
        session-modes registry, Plan 00501). A failure to reach the registry
        is logged at WARNING and reported as False -- it never changes the
        Stop decision itself.

        Args:
            hook_input: The Stop event's hook input (for session_id).
            text: The current turn's full STOPPING BECAUSE: message text.

        Returns:
            None when the text does not match a human-blocked shape (not
            applicable -- Branch 2 ALLOWed for an unrelated reason). Otherwise
            True/False for whether the marker was actually written -- Plan
            00314 field observability: a matching text that ends up False
            (a synthetic event, missing session_id, no project context, or an
            OSError from the registry write) is exactly the "matched but not armed"
            case that was previously invisible outside the volatile log ring.
        """
        if not _declares_human_blocked(text):
            return None
        if event_synthetic_source(hook_input) is not None:
            # Plan 00466 N12: the marker silences a session's failsafe cron,
            # and a probe must never switch recovery off for any session.
            logger.debug("human-blocked marker: synthetic event, skipping")
            return False
        session_id = hook_input.get(HookInputField.SESSION_ID)
        if not isinstance(session_id, str) or not session_id:
            logger.debug("human-blocked marker: no session_id, skipping")
            return False
        entry = declared_blocked_entry(session_id, entered_at=time.time())
        try:
            get_data_layer().session_modes.enter(
                entry, evidence="the agent's stop declared it is blocked on the human"
            )
        except (RuntimeError, OSError) as e:
            log_and_continue(
                logger,
                e,
                reason="the session-modes registry could not record awaiting-human, so this stop is reported as not armed (False) and the session's cron ticks keep arriving",
            )
            return False
        return True

    def _is_qa_failure(self, reader: TranscriptReader) -> bool:
        """Return True if the last QA Bash command's OWN result indicates failure.

        The Bash tool_use is paired with ITS tool_result by tool_use_id so a
        non-Bash tool that ran afterwards cannot cause QA detection to inspect
        an unrelated result. Failure is decided by anchored/structured signals
        (see _QA_FAILURE_PATTERNS), never by bare substrings that also appear
        in passing verbose output.

        Args:
            reader: Loaded transcript reader

        Returns:
            True if a QA tool ran and its own result contains a failure signal
        """
        bash_use: ContentBlock | None = reader.get_last_bash_tool_use(current_turn_only=True)
        if bash_use is None:
            return False
        tool_input = bash_use.tool_input if bash_use.tool_input else {}
        command = tool_input.get("command", "")
        if not any(pat in command for pat in self._QA_TOOL_PATTERNS):
            return False

        # Pair the Bash tool_use with its OWN result by id. Fall back to the
        # latest tool_result only when the tool_use carries no id (legacy
        # transcripts) — pairing by id is the correct, unambiguous path.
        tool_use_id = bash_use.raw.get("id", "") if bash_use.raw else ""
        result_text: str | None = reader.get_tool_result_text_by_id(tool_use_id)
        if result_text is None:
            result_text = reader.get_last_tool_result_text()

        return self._result_indicates_failure(result_text)

    def _result_indicates_failure(self, result_text: str) -> bool:
        """Return True if QA result text matches any structured failure signal.

        Args:
            result_text: The QA tool's own result text

        Returns:
            True if any anchored failure pattern matches
        """
        return any(
            re.search(pattern, result_text, re.MULTILINE) for pattern in self._QA_FAILURE_PATTERNS
        )

    def _current_turn_explanation(
        self, reader: TranscriptReader | None, payload: str | None
    ) -> str | None:
        """The current turn's text when it explains the stop, else None.

        Claude Code puts the final assistant message on the Stop payload as
        ``last_assistant_message``, and writes it to the transcript seconds later, after
        a bounded poll can give up (#948). So a non-empty payload message (``payload``,
        as :func:`_payload_message` judged it) is the authority for this turn, both
        ways: an earlier explained line in the transcript never excuses a payload
        without the prefix. The transcript is read only when there is no payload message.
        """
        if payload is not None:
            return payload if _text_has_stop_prefix(payload) else None
        if reader is None:
            return None
        msg = self._resolve_current_turn_message(reader)
        if msg is None or not self._message_has_stop_explanation(msg):
            return None
        return self._message_text(msg)

    def _has_stop_explanation(self, reader: TranscriptReader) -> bool:
        """Return True if the CURRENT turn's assistant message explains the stop.

        Thin wrapper over _resolve_current_turn_message() +
        _message_has_stop_explanation(); kept for callers/tests that only need
        the boolean answer.

        Args:
            reader: Loaded transcript reader

        Returns:
            True if any line in any text block of the CURRENT turn starts with
            the STOPPING BECAUSE: prefix
        """
        msg = self._resolve_current_turn_message(reader)
        return msg is not None and self._message_has_stop_explanation(msg)

    def _resolve_current_turn_message(self, reader: TranscriptReader) -> TranscriptMessage | None:
        """Return the CURRENT turn's assistant message, or None if unverifiable.

        Turn-freshness — the hard part. When the Stop hook fires, Claude Code may
        not have flushed the current turn's assistant text. Reading the transcript
        then can return the WRONG turn's message, in one of two shapes:

        1. Incomplete tail: the current turn's text is not written yet (thinking
           only, or the last entry is the user's prompt). ``complete`` is False.
        2. Stale-but-complete tail: NEITHER the new user prompt NOR the new
           assistant response has flushed, so the tail is the PREVIOUS turn's
           COMPLETE message. ``complete`` is True but its entry ``timestamp`` is
           old. This is the window that produced the "double STOPPING BECAUSE:"
           report — the previous fix only detected shape 1.

        Both shapes trigger a bounded re-read poll for the real current-turn
        content. A complete tail with a recent timestamp is trusted immediately
        (the common case), so normal stops incur no extra latency.

        Known residual: on a transcript with NO entry timestamps (synthetic/legacy
        only — real Claude Code always stamps entries) a fully-unflushed stale tail
        cannot be told apart from a genuine current message. The complete fix would
        be a turn-correlation id passed on the Stop ``hook_input``, which Claude
        Code does not currently provide.

        Returns None when nothing verifiably belonging to THIS stop arrived
        within the poll budget — a genuinely delayed stop re-fires and is
        re-evaluated once its fresh, recent message lands; trusting the
        possibly-stale tail is exactly the misread this guard exists to prevent.

        Args:
            reader: Loaded transcript reader

        Returns:
            The current turn's assistant message, or None if it cannot be
            verified as belonging to this stop
        """
        msg = reader.get_last_assistant_message()
        if not msg:
            return None

        # A "complete" tail is the last transcript entry AND already carries text.
        complete = _message_has_text(msg) and _transcript_last_is_assistant(reader)

        # A complete tail older than the freshness threshold is a suspected stale
        # previous-turn message (shape 2). age is None when the entry carries no
        # timestamp — treated as not-stale for backward compatibility.
        age = _message_age_seconds(msg, datetime.now(tz=UTC))
        suspect_stale = complete and age is not None and age > _STALE_TAIL_THRESHOLD_SECONDS

        if complete and not suspect_stale:
            return msg

        # Poll for the current turn's content. From a complete-but-stale tail we
        # only accept a DIFFERENT (newer-uuid) assistant message; from an
        # incomplete tail any complete assistant message qualifies.
        previous_uuid = msg.uuid if complete else None
        fresh = self._await_fresh_assistant_message(reader, previous_uuid)
        if fresh is not None:
            return fresh

        # Poll found no superseding message within the budget. If we started from
        # a COMPLETE tail, trust it: a complete final message that nothing
        # supersedes across the whole poll is overwhelmingly the genuine current
        # turn that merely finished a few seconds before the Stop hook fired
        # (routine right after a /compact, where the final message is already
        # older than _STALE_TAIL_THRESHOLD_SECONDS). Returning None here judged
        # such a message 'unexplained' and forced a duplicate STOPPING BECAUSE:
        # (the reported double-stop bug). The residual leak — a stale prefixed
        # tail masking a current no-prefix stop whose content never flushes in
        # budget — is strictly rarer and self-corrects on the next re-fire, and a
        # genuine newer message IS adopted above whenever one exists. Only a truly
        # INCOMPLETE tail (no current-turn text at all) stays unresolved.
        if complete:
            return msg
        return None

    @staticmethod
    def _message_has_stop_explanation(msg: TranscriptMessage) -> bool:
        """Return True if any line in the message carries the stop prefix.

        Checks each content block independently to avoid false negatives from
        block joining. When TranscriptReader joins multiple text blocks with ' '
        (space), 'STOPPING BECAUSE:' at the start of a later block ends up
        mid-line in the joined string and the startswith check fails. Checking
        per-block preserves the original line boundaries. Falls back to the
        joined content string for legacy/string-format messages.

        Args:
            msg: The resolved current-turn assistant message

        Returns:
            True if any line in any text block starts with STOPPING BECAUSE:
        """
        for block in msg.content_blocks:
            if block.block_type == "text" and block.text:
                if _text_has_stop_prefix(block.text):
                    return True
        return _text_has_stop_prefix(msg.content)

    @staticmethod
    def _message_text(msg: TranscriptMessage) -> str:
        """Return the full text of a message, preserving block line boundaries.

        Args:
            msg: A transcript assistant message

        Returns:
            All text-block contents joined with newlines, or the joined
            content string for legacy/string-format messages
        """
        texts = [
            block.text for block in msg.content_blocks if block.block_type == "text" and block.text
        ]
        if texts:
            return "\n".join(texts)
        return msg.content

    def _await_fresh_assistant_message(
        self, reader: TranscriptReader, previous_uuid: str | None
    ) -> TranscriptMessage | None:
        """Poll the transcript for the current turn's complete assistant message.

        Reloads the transcript up to a bounded number of times, waiting briefly
        between reads, to let Claude Code finish flushing the current turn. A
        candidate qualifies only when it is the last transcript entry and carries
        text; when we began from a complete-but-stale tail it must additionally
        have a different uuid from that stale message (i.e. genuinely newer
        content). Returns None if no qualifying message appears within the budget.

        Args:
            reader: The reader whose transcript path is polled
            previous_uuid: The uuid of the suspected-stale tail to supersede, or
                None when starting from an incomplete tail (any complete message
                qualifies)

        Returns:
            The fresh assistant message, or None if none appeared in time
        """
        transcript_path = getattr(reader, "_path", None)
        if not transcript_path:
            return None
        parsed_signature: tuple[int, int] | None = None
        for _ in range(_HAS_EXPLANATION_RETRY_ATTEMPTS):
            time.sleep(_HAS_EXPLANATION_RETRY_DELAY_SECONDS)
            # Plan 00648 Task 2.2: a file unchanged since the last parse holds
            # nothing new, and that parse already rejected it. Skipping makes the
            # poll cost one stat per attempt, not a tail parse that grows with
            # the transcript.
            signature = _transcript_signature(transcript_path)
            if signature == parsed_signature:
                continue
            parsed_signature = signature
            retry_reader = TranscriptReader()
            # Bounded tail read (Plan 00177): a whole-file re-parse per poll
            # iteration on a large transcript is exactly what blows the client
            # socket budget. Only the tail (last assistant message) is needed.
            retry_reader.load_tail(transcript_path)
            candidate = retry_reader.get_last_assistant_message()
            if candidate is None:
                continue
            if not (_message_has_text(candidate) and _transcript_last_is_assistant(retry_reader)):
                continue
            if previous_uuid is not None and candidate.uuid == previous_uuid:
                # Same stale message still at the tail — keep waiting.
                continue
            return candidate
        return None

    def _log_stop_event(
        self,
        hook_input: dict[str, Any],
        decision: Decision,
        reason: str,
        *,
        marker_written: bool | None = None,
    ) -> None:
        """Log stop event to JSONL file for debugging.

        Appends one JSON line to {project_root}/untracked/stop-events.jsonl.
        Silently ignores write errors — this is non-critical logging.

        Args:
            hook_input: Original hook input
            decision: Decision made by the handler
            reason: Reason string (may be empty for ALLOW)
            marker_written: Plan 00314 field observability for the Branch 2
                ALLOW path only -- ``_maybe_record_human_blocked_marker``'s
                outcome (True/False), or None when it was never applicable
                (the stop text did not match a human-blocked shape, or this
                is a different branch entirely). Written to the record as
                ``marker_written`` only when not None, so "matched but not
                armed" (False) is diagnosable in the field without the
                volatile in-memory log ring.

        Plan 00337 Task 5.0 adds two discriminators, because nothing here
        joined a record to the turn it came from and that blocked measurement
        rather than merely inconveniencing it:

        - ``session_id`` separates sessions. Free -- already in the input.
        - ``transcript_bytes`` separates turns WITHIN a session. The transcript
          is append-only, so its size is monotonic and reachable in O(1) via
          ``stat`` with no parsing. Two consecutive records sharing a size are
          one stop logged twice (a hook re-fire); a small growth is a
          text-only turn that stopped again; a large one is real work.

        Both are OMITTED when unavailable rather than written as null, the
        same idiom ``marker_written`` already uses -- an absent key is honestly
        absent, where a null would have to be told apart from a real zero. And
        both honour the existing contract that this logger never affects the
        Stop decision: a missing transcript costs the field, not the record.
        """
        try:
            untracked_dir: Path = ProjectContext.daemon_untracked_dir()
            log_path = untracked_dir / "stop-events.jsonl"
            # Plan 00239: owner-only, explicit at the create site so it survives a
            # regression of the daemon umask.
            make_private_dir(log_path.parent)
            entry: dict[str, Any] = {
                "timestamp": datetime.now(tz=UTC).isoformat(),
                "decision": decision.value,
                "reason_prefix": reason[:80],
                "stop_hook_active": bool(hook_input.get("stop_hook_active", False)),
            }
            if marker_written is not None:
                entry["marker_written"] = marker_written
            session_id = hook_input.get(HookInputField.SESSION_ID)
            if isinstance(session_id, str) and session_id:
                entry["session_id"] = session_id
            transcript_bytes = _transcript_size(hook_input)
            if transcript_bytes is not None:
                entry["transcript_bytes"] = transcript_bytes
            entry.update(_route_metadata(hook_input))
            # Plan 00466 N12: a `probe_as: main` probe reaches this handler,
            # so its line must be told apart from a real stop, as in
            # verdicts.jsonl. Omitted for real traffic, like the fields above.
            synthetic = event_synthetic_source(hook_input)
            if synthetic is not None:
                entry[VERDICT_SYNTHETIC_FIELD] = synthetic
            with open_private_append(log_path) as f:
                f.write(json.dumps(entry) + "\n")
            # Plan 00181: bound the append-only log (keep newest half on breach).
            cap_log_file(
                log_path,
                max_bytes=_STOP_EVENTS_MAX_BYTES,
                retain_bytes=_STOP_EVENTS_MAX_BYTES // 2,
            )
        except (RuntimeError, OSError) as e:
            log_and_continue(
                logger,
                e,
                reason="the stop-events log is a diagnostic trail; a lost line must never change the stop decision already made",
                level=logging.DEBUG,
            )

    # Double-quoted (straight or curly) and inline-code spans on one line.
    _CODE_SPAN_RE: ClassVar[re.Pattern[str]] = re.compile(r"`[^`\n]*`")
    _QUOTED_SPAN_RE: ClassVar[re.Pattern[str]] = re.compile(r'"[^"\n]*"|“[^”\n]*”')

    @classmethod
    def _strip_mentioned_spans(cls, text: str) -> str:
        """Blank out quoted and inline-code spans, which mention phrases without asking.

        Code spans keep an empty backtick pair so the "may I run `cmd`" lookahead
        still sees a named command; quoted spans are dropped, along with any "?".
        """
        without_code = cls._CODE_SPAN_RE.sub("``", text)
        return cls._QUOTED_SPAN_RE.sub("", without_code)

    def _contains_confirmation_pattern(self, text: str) -> bool:
        """Check if text contains a confirmation pattern.

        Args:
            text: Text to check

        Returns:
            True if text contains a confirmation pattern
        """
        text_lower = text.lower()
        for pattern in self.CONFIRMATION_PATTERNS:
            if re.search(pattern, text_lower, re.IGNORECASE):
                return True
        return False

    def _contains_error_pattern(self, text: str) -> bool:
        """Check if text contains an error pattern.

        Args:
            text: Text to check

        Returns:
            True if text contains an error pattern (should not auto-continue)
        """
        text_lower = text.lower()
        return any(re.search(pattern, text_lower, re.IGNORECASE) for pattern in self.ERROR_PATTERNS)

    def _contains_error_question_pattern(self, text: str) -> bool:
        """Check if text contains an error-question pattern.

        These are patterns where Claude is asking how to handle an error,
        e.g. "what would you like me to do?". Only used when continue_on_errors
        is True to auto-continue through error recovery.

        Args:
            text: Text to check

        Returns:
            True if text contains an error-question pattern
        """
        text_lower = text.lower()
        return any(
            re.search(pattern, text_lower, re.IGNORECASE)
            for pattern in self.ERROR_QUESTION_PATTERNS
        )

    def get_rules(self) -> list[Rule]:
        """Return the 5 Rule objects backing this handler's DENY branches."""
        return list(self._rules)

    def get_claude_md(self) -> str | None:
        """Return CLAUDE.md guidance about the stop explanation requirement."""
        return (
            "### Stop Explanation Required\n\n"
            "Before stopping, **prefix your final message** with `STOPPING BECAUSE:` "
            "followed by a clear reason:\n\n"
            "```\n"
            "STOPPING BECAUSE: all tasks complete, QA passes, daemon restart verified.\n"
            "```\n\n"
            "**Why**: The stop hook enforces intentional stops. Stopping without an "
            "explanation triggers an auto-block that asks you to explain or continue.\n\n"
            "**Alternatives**:\n"
            "- `STOPPING BECAUSE: <reason>` — stops cleanly with explanation\n"
            "- Continue working — no need to stop unless all work is genuinely complete\n\n"
            "**Do NOT**:\n"
            "- Stop mid-task without explanation\n"
            "- Ask confirmation questions and then stop (the hook auto-continues those)\n"
            "- Smuggle a rhetorical continue question inside a `STOPPING BECAUSE:` "
            "message ('STOPPING BECAUSE: slice 1 done. Want me to build slice 2?') "
            "— this is HARD-BLOCKED; the prefix does not exempt tautological "
            "questions. Just continue with the next unit of work\n"
            "- Use `AUTO-CONTINUE` unless you intend to keep working indefinitely\n\n"
            "**Before asking a question, evaluate it critically**:\n"
            "- Tautological/rhetorical questions with obvious answers "
            '("Should I continue?", "Would you like me to proceed?") '
            "— do NOT ask, just do it\n"
            "- Errors with a clear next step "
            '("The test failed, should I fix it?") '
            "— do NOT ask, just fix it\n"
            "- Genuine choice questions where all options are valid "
            '("Which of A, B, or C should we use?") '
            "— these deserve a response. Use "
            "`STOPPING BECAUSE: need user input` and ask your question\n\n"
            "**Recovering from a `tool_use_error` — do NOT stop silently**:\n\n"
            "Some tool errors require an explicit recovery action, not a halt. "
            "The most common shape:\n"
            "- You call `Edit` or `Write` on a file you have not yet read.\n"
            "- Claude Code returns a `tool_use_error` (e.g. "
            '"File has not been read yet").\n'
            "- The correct recovery is **Read the file, then retry Edit/Write** — "
            "**do not stop**. Stopping silently after a tool error triggers a "
            "Stop-hook re-entry loop and wastes a turn.\n\n"
            "**Rule: Read before Edit/Write.** If you must edit a file you have not "
            "read, Read it first in the same turn. The daemon's Stop handler will "
            "detect a `tool_use_error` followed by a silent stop and re-fire to "
            "force recovery.\n\n"
            "**On Stop hook re-entry (the hook fires again after a prior block)**: "
            "your next response is treated like any other — it must either prefix "
            "with `STOPPING BECAUSE:` or continue the work. Re-entry does not "
            "exempt you from the explanation rule.\n\n"
            "**If you are stopping because you are blocked ONLY on the human, "
            "declare it — it turns the failsafe cron and every declared "
            "`persistent_crons` job off**. Put the token "
            f"immediately after the prefix:\n\n```\nSTOPPING BECAUSE: "
            f"{_AWAITING_HUMAN_SENTINEL} the owner has to choose between A and B "
            "before anything else can move.\n```\n\n"
            "The token is matched exactly, so any wording after it works. These "
            "older phrasings are also still recognised, and are kept working "
            "rather than extended — a new wording is handled by the token, not "
            "by adding another phrase here:\n\n"
            + "".join(f"- `{example}`\n" for example in _HUMAN_BLOCKED_EXAMPLES)
            + "\n"
            "Either form in your `STOPPING BECAUSE:` line records a marker that "
            "makes the daemon drop the next hourly failsafe-cron tick, and every "
            "declared job's tick, before it reaches you, at zero token cost. "
            "Another cron's tick never clears it, provided its prompt still "
            "carries the daemon's `[tick:...]` first line. Without one, every tick costs a "
            "full turn to read and answer with nothing. The next real user "
            "message clears the marker and hourly ticks resume; it also expires "
            "on its own, so a mistake here costs you at most a day of ticks. "
            "The marker is the `awaiting-human` session mode, ended only by a "
            "human prompt in THIS session; every mode and what it suppresses: "
            "`CLAUDE/SessionModes.md`.\n\n"
            "**Only when it is the ONLY thing blocking you.** A stop that "
            "merely mentions waiting on someone while other work remains "
            "must not use these shapes — that would silence a tick you could "
            "have used. If there is work you could still do, do it instead of "
            "stopping.\n\n"
            "**An `[awaiting-human]` stop must also schedule a one-off stand-in.** "
            "With `persistent_crons.enabled`, a main-thread stop that declares it "
            "is blocked on the human is denied until `session_crons` holds a cron "
            "led by `[tick:stand-in]`; the deny gives the exact `CronCreate` "
            "(`recurring: false`, about `options.stand_in_delay_hours` = 3 hours "
            "out, valid above 0 and below 24). If the marker is still live when it "
            "fires, a `model: fable` sub-agent picks among the options you laid out "
            "and the choice is journalled as the stand-in's ruling, never the "
            "owner's. It may choose only engineering options: releases, force and "
            "remote-branch deletes, QA suppressions, history rewrites, upgrade "
            "approvals and anything a guard says to ask the user stay blocked. The "
            "stand-in tick is not dropped by the live marker, and a sub-agent or "
            "teammate stop is never asked for one."
        )

    def get_acceptance_tests(self) -> list[Any]:
        """Return acceptance tests for this handler."""
        from claude_code_hooks_daemon.core import (
            AcceptanceTest,
            Decision,
            RecommendedModel,
            TestType,
        )

        return [
            AcceptanceTest(
                title="auto continue stop handler test",
                command='echo "test"',
                description="Tests auto continue stop handler functionality",
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[r".*"],
                safety_notes="Context/utility handler - minimal testing required",
                test_type=TestType.CONTEXT,
                requires_event="Stop event",
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
        ]
