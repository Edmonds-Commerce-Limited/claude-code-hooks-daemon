"""Hook protocol field constants - single source of truth.

This module defines all JSON field names used in the hook protocol
between Claude Code CLI and the hooks daemon. These field names use
camelCase format as per the protocol specification.

Usage:
    from claude_code_hooks_daemon.constants import HookInputField, HookOutputField

    # In handler matches():
    tool_name = hook_input.get(HookInputField.TOOL_NAME)

    # In HookResult:
    return HookResult(
        decision=Decision.ALLOW,
        context={HookOutputField.GUIDANCE: "Use absolute paths"}
    )
"""

from __future__ import annotations

from typing import Final


class HookInputField:
    """Hook input field names (snake_case) - single source of truth.

    These are the field names that appear in hook input JSON from
    Claude Code hooks daemon. The internal protocol uses snake_case.

    Input Structure (varies by hook type):
        {
            "hook_event_name": str,
            "tool_name": str,          # PreToolUse, PostToolUse
            "tool_input": dict,        # PreToolUse, PostToolUse
            "tool_output": dict,       # PostToolUse
            "session_id": str,         # Most hooks
            "transcript_path": str,    # Most hooks
            "message": str,            # UserPromptSubmit, SessionStart
            "prompt": str,             # Stop, SubagentStop
            ...
        }
    """

    # Common fields (present in most hooks)
    HOOK_EVENT_NAME = "hook_event_name"
    SESSION_ID = "session_id"
    TRANSCRIPT_PATH = "transcript_path"
    CWD = "cwd"
    PERMISSION_MODE = "permission_mode"
    # The per-session scratchpad Claude Code provisions under the system temp
    # directory and tells the agent to use for temporary files. Absent when
    # the harness provisioned none (a background session, an older client).
    SCRATCHPAD_DIR = "scratchpad_dir"
    # NOT sent by Claude Code: the hostname override (HOOKS_DAEMON_HOSTNAME, then
    # CCY_HOST_HOSTNAME) the SESSION exported, stamped on the payload by the
    # init.sh transport or, on the byte-pump relay, by the daemon reading the
    # connected process's environment. Absent when the session set neither.
    # Consumed via utils.cron_hosts.effective_hostname (Plan 00470 Task 6.1).
    SESSION_HOSTNAME = "hooks_daemon_hostname"
    # NOT sent by Claude Code: the session's TEAMCHAT_RUNTIME and TEAMCHAT_KIT,
    # stamped like SESSION_HOSTNAME (init.sh, or the daemon from the connected
    # process's environment). The pair comes from one source: a readable
    # session environment replaces or removes payload values. Absent
    # outside a teamchat session. Consumed via
    # utils.teamchat_seat.SessionSignals.from_hook_input (Plan 00631 Task 2.2).
    TEAMCHAT_RUNTIME = "teamchat_runtime"
    TEAMCHAT_KIT = "teamchat_kit"
    # NOT sent by Claude Code: set by the generated status-line forwarder's fast
    # path (issue #131) to ask the Status per-event socket for the bare status
    # text instead of the JSON response. The daemon pops it before dispatch.
    RAW_TEXT = "hooks_daemon_raw_text"
    # NOT sent by Claude Code: the terminal size the status-line client read
    # from COLUMNS / LINES, so the status text can wrap to it.
    TERMINAL_COLUMNS = "terminal_columns"
    TERMINAL_LINES = "terminal_lines"
    # NOT sent by Claude Code: the pid of the hook process on the other end of the
    # event socket, stamped by the daemon from SO_PEERCRED. Consumed by
    # utils.session_thread_group to tell later threads of one Claude Code session
    # from its initial thread (Plan 00470 Task 6.4). Absent when unknown.
    PEER_PID = "hooks_daemon_peer_pid"
    # NOT sent by Claude Code: the PATH of the hook process on the other end of
    # the event socket (the session's own PATH), stamped by the daemon from that
    # process's environment, so the lint gates can find a tool the session's
    # shell finds even when the daemon was started with a different PATH
    # (GitHub #825). Any caller-supplied value is removed. Absent when unknown.
    SESSION_PATH = "hooks_daemon_session_path"

    # Tool-related fields (PreToolUse, PostToolUse)
    TOOL_NAME = "tool_name"
    TOOL_INPUT = "tool_input"
    # A real PostToolUse event carries "tool_response", NEVER "tool_output" —
    # POST_TOOL_USE_INPUT_SCHEMA requires the former and explicitly rejects the
    # latter. A TOOL_OUTPUT constant lived here with no user in src/, so the one
    # handler reading the response defined the correct name privately while this
    # module published only the wrong one. Naming a never-present field as a peer
    # of the real ones makes NO MAGIC lead an author straight into a silent read
    # of nothing, so the wrong name is not kept here in any form.
    TOOL_RESPONSE = "tool_response"
    TOOL_USE_ID = "tool_use_id"

    # Message/prompt fields
    MESSAGE = "message"
    PROMPT = "prompt"

    # Session fields
    SESSION_NAME = "session_name"
    SESSION_METADATA = "session_metadata"
    SESSION_STATISTICS = "session_statistics"

    # Agent fields (subagent hooks)
    AGENT_ID = "agent_id"
    AGENT_TYPE = "agent_type"
    AGENT_TRANSCRIPT_PATH = "agent_transcript_path"

    # Stop/SubagentStop fields. CONDITIONAL, not merely optional -- an absent
    # SESSION_CRONS means "no information", never "no crons exist" (Plan
    # 00416; contracts/claude-code-hooks/Stop.json).
    SESSION_CRONS = "session_crons"
    # Same conditionality, same reading: an absent BACKGROUND_TASKS is
    # "unknown", never "nothing is running" (Plan 00419 N5;
    # contracts/claude-code-hooks/Stop.json). Entries carry id/type/status/
    # description/command, and an in-process teammate that has gone IDLE is
    # still listed with status "running".
    BACKGROUND_TASKS = "background_tasks"

    # PreCompact fields (contracts/claude-code-hooks/PreCompact.json). TRIGGER
    # is "manual" for a `/compact` or "auto"; CUSTOM_INSTRUCTIONS is the
    # `/compact` argument, null when none was given.
    TRIGGER = "trigger"
    CUSTOM_INSTRUCTIONS = "custom_instructions"

    # Notification fields
    NOTIFICATION_TYPE = "notification_type"
    NOTIFICATION_DATA = "notification_data"

    # Permission fields
    PERMISSION_REQUEST = "permission_request"
    PERMISSION_SUGGESTIONS = "permission_suggestions"
    # DEPRECATED: permission_type does not exist in real PermissionRequest events.
    # Real events use permission_suggestions array + tool_name.
    # Kept for backward compatibility only — do NOT use in new code.
    PERMISSION_TYPE = "permission_type"

    # PostToolUseFailure field (contracts/claude-code-hooks/PostToolUseFailure.json).
    # The top-level failure text a failed tool call delivers -- a DIFFERENT
    # field from HookOutputField.ERROR above, which is an OUTPUT-side tag this
    # daemon's own advisories can carry, never an input field name.
    ERROR = "error"


class HookOutputField:
    """Hook output field names (camelCase) - single source of truth.

    These are the field names that can appear in hook output JSON
    returned to Claude Code CLI. The protocol uses camelCase for field names.

    Output Structure (varies by hook type):
        {
            "hookSpecificOutput": {
                "decision": str,             # "allow" | "deny" | "modify"
                "reason": str,               # Optional explanation
                "additionalContext": str,    # Optional context for LLM
                "guidance": str,             # Optional guidance
                "modifiedInput": dict,       # For "modify" decision
                ...
            }
        }
    """

    # Top-level output wrapper
    HOOK_SPECIFIC_OUTPUT = "hookSpecificOutput"
    HOOK_EVENT_NAME = "hookEventName"

    # Decision fields
    DECISION = "decision"
    REASON = "reason"

    # Context fields for LLM
    ADDITIONAL_CONTEXT = "additionalContext"
    GUIDANCE = "guidance"
    WARNING = "warning"
    ERROR = "error"

    # Permission decision fields
    PERMISSION_DECISION = "permissionDecision"
    PERMISSION_DECISION_REASON = "permissionDecisionReason"

    # Modification fields (for "modify" decision)
    MODIFIED_INPUT = "modifiedInput"
    MODIFIED_TOOL_INPUT = "modifiedToolInput"
    MODIFIED_MESSAGE = "modifiedMessage"

    # Status line fields
    STATUS_LINE_LEFT = "statusLineLeft"
    STATUS_LINE_RIGHT = "statusLineRight"
    STATUS_LINE_CENTER = "statusLineCenter"


# Decision values (from hook_result.py Decision enum)
class PermissionDecision:
    """Permission decision values for permission hooks."""

    ALLOW = "allow"
    DENY = "deny"
    MODIFY = "modify"


class SocketLimit:
    """Unix-socket wire-protocol size limits.

    The daemon's request channel is newline-delimited JSON read with
    ``asyncio.StreamReader.readline()``. asyncio's default StreamReader buffer
    limit is 64KiB; a single PostToolUse Edit on this repo's own ``cli.py``
    (~102KB source x2 for old_string+new_string) blows past that and
    ``readline()`` raises ``LimitOverrunError`` ("Separator is found, but
    chunk is longer than limit"). The bare ``except Exception`` in
    ``_handle_client`` then returns ``{"error": ...}`` and the hook's advisory
    context is silently dropped — a recurring contributor to the silent-stop
    pattern dogfooded in this repo (Plan 00101 Phase 10).

    16MiB is comfortably above any realistic hook payload (full-file Edits,
    massive transcript_path snippets) while still bounding memory use per
    connection. If a real workload ever needs more, raise this constant —
    do NOT switch back to chunked reads, because the newline-delimited
    protocol relies on ``readline()`` framing.
    """

    REQUEST_BUFFER_BYTES = 16 * 1024 * 1024  # 16 MiB


class RawTextReply:
    """The wire shape of a raw-text status reply (issue #131)."""

    # The first byte of every raw-text reply: the ASCII record separator. A
    # daemon from before raw-text mode answers with JSON, which never starts
    # with this byte, so the client can tell the two apart and print only a
    # reply that carries it. Printable text and JSON cannot begin with it.
    SENTINEL = "\x1e"

    # What init.sh's python rung prints for an error response and for a reply
    # with no text, so the two rungs show the same line.
    ERROR_PREFIX = "⚠️ ERROR: "
    NO_STATUS_DATA = "⚠️ NO STATUS DATA"


class RequestEnvelopeField:
    """Optional top-level fields of the request envelope init.sh sends.

    The envelope is ``{"event": ..., "hook_input": ...}`` plus these. init.sh
    cannot import this module, so it carries a literal copy of each value,
    pinned equal by a test.
    """

    # The relay binary path the generated relay guard could not run (missing,
    # not executable, or not an ELF or ``#!`` file). Present only when the
    # guard fell through to the bash path for that reason (Plan 00529).
    RELAY_UNUSED = "relay_unused"


#: The session environment variables a teamchat seat is read from. Defined in
#: this leaf module because both ``daemon.server`` (stamping them on the
#: payload) and ``utils.teamchat_seat`` (reading them) need them, and the seat
#: module reaches the ``daemon`` package through ``safe_signal``: a definition
#: in ``teamchat_seat`` makes a cold import circular.
TEAMCHAT_RUNTIME_ENV_VAR: Final[str] = "TEAMCHAT_RUNTIME"
TEAMCHAT_KIT_ENV_VAR: Final[str] = "TEAMCHAT_KIT"

#: Carries the daemon root to hooks-relay. Twin of ``DAEMON_ROOT_ENV`` in
#: relay/hooks_relay.rs. Only the forwarder's relay guard sets it, so the daemon
#: reads it from a relay peer's environment to tell a call that came through the
#: bash forwarder from one a settings command sent straight to the relay (Plan
#: 00652 Task 2.3). Defined here, a leaf module, because ``daemon.server`` needs
#: it and importing the install package from there is circular.
RELAY_DAEMON_ROOT_ENV: Final[str] = "HOOKS_DAEMON_RELAY_DAEMON_ROOT"


__all__ = [
    "RELAY_DAEMON_ROOT_ENV",
    "TEAMCHAT_KIT_ENV_VAR",
    "TEAMCHAT_RUNTIME_ENV_VAR",
    "HookInputField",
    "HookOutputField",
    "PermissionDecision",
    "RawTextReply",
    "RequestEnvelopeField",
    "SocketLimit",
]
