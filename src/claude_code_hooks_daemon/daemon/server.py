"""Asyncio-based Unix socket server for Claude Code Hooks daemon.

This module provides the core daemon server that eliminates process spawn overhead
by maintaining a long-lived Python process with handlers loaded in memory.

Logging:
- All logs stored in memory via MemoryLogHandler (circular buffer, 1000 records,
  and 1000 more from INFO upwards)
- ERROR level and above also output to stderr for critical visibility
- No file logging - query logs via CLI or socket API
"""

import asyncio
import contextlib
import datetime
import enum
import errno
import fcntl
import json
import logging
import os
import shutil
import signal
import socket
import stat
import struct
import sys
import time
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any, Final, Protocol, Self, runtime_checkable

from claude_code_hooks_daemon.constants import Timeout
from claude_code_hooks_daemon.constants.events import wired_event_metas
from claude_code_hooks_daemon.constants.modes import DaemonMode, ModeConstant, SessionModeIPC
from claude_code_hooks_daemon.constants.protocol import (
    TEAMCHAT_KIT_ENV_VAR,
    TEAMCHAT_RUNTIME_ENV_VAR,
    HookInputField,
    RawTextReply,
    SocketLimit,
)
from claude_code_hooks_daemon.core.debouncer import shutdown_debouncer
from claude_code_hooks_daemon.core.hook_result import HookResult
from claude_code_hooks_daemon.core.input_schemas import get_input_schema
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.daemon.arrival_path import (
    ArrivalCounter,
    ArrivalPath,
    classify_event_socket_peer,
)
from claude_code_hooks_daemon.daemon.config import DaemonConfig
from claude_code_hooks_daemon.daemon.memory_log_handler import MemoryLogHandler
from claude_code_hooks_daemon.daemon.paths import (
    clear_draining,
    get_untracked_dir,
    is_pid_alive,
    mark_draining,
    parse_pid_text,
    remove_stale_draining_markers,
    socket_path_overflow,
)
from claude_code_hooks_daemon.daemon.payload_capture import capture_payload, resolve_capture_dir
from claude_code_hooks_daemon.daemon.rss_ceiling import (
    RSS_CHECK_INTERVAL_SECONDS,
    RecycleRecord,
    RssReader,
    current_rss_mib,
    watch_rss_ceiling,
)
from claude_code_hooks_daemon.daemon.session_mode_ipc import handle_session_mode_action
from claude_code_hooks_daemon.utils import secret_file_matching as sfm
from claude_code_hooks_daemon.utils.cli_command import recovery_command
from claude_code_hooks_daemon.utils.cron_hosts import (
    PeerHostname,
    hostname_override_of_process,
    peer_hostname_from_environ,
    process_environ,
)
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.scratch_dir import ensure_scratch_dir
from claude_code_hooks_daemon.utils.secret_redaction import (
    REDACTED_PLACEHOLDER,
    WITHHELD_PLACEHOLDER,
    SecretWordListUnreadableError,
    get_active_secret_terms,
    redaction_index_map,
)
from claude_code_hooks_daemon.utils.ssh_agent import call_bound_to_peer
from claude_code_hooks_daemon.version import __version__

# Global memory log handler - accessible for log queries
_memory_log_handler: MemoryLogHandler | None = None

logger = logging.getLogger(__name__)

# Log-query level filtering (Findings #46/#47). The numeric level is the single
# source of truth — filtering keys off LogRecord.levelno, never a substring of
# the rendered line. Names are validated at the socket boundary against this map.
_LOG_LEVEL_NUMBERS: dict[str, int] = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARNING": logging.WARNING,
    "ERROR": logging.ERROR,
    "CRITICAL": logging.CRITICAL,
}
_VALID_LOG_LEVEL_NAMES = frozenset(_LOG_LEVEL_NUMBERS)

# How much of a blocking response is written to the DEBUG log. Enough to
# diagnose a block, bounded so one response cannot flood the log.
BLOCKING_RESPONSE_LOG_CHARS: Final[int] = 1000

# The decision values that stop the user. ``ask`` sits beside ``deny`` because
# it interrupts just as a block does.
_DECISION_BLOCK: Final[str] = "block"
_INTERRUPTING_DECISIONS: Final[frozenset[str]] = frozenset({"deny", "ask"})

# Read granularity for `_read_event_payload`'s bounded EOF read loop. Not a
# protocol limit like `SocketLimit.REQUEST_BUFFER_BYTES` -- just the chunk
# size each `reader.read()` call requests before the running total is
# checked against that limit.
_EVENT_PAYLOAD_READ_CHUNK_BYTES: Final[int] = 65536

# Cap on how much MORE an oversized legacy-socket request is drained past
# `SocketLimit.REQUEST_BUFFER_BYTES` before giving up (Plan 00466 N40 m5).
# Draining exists so the peer's still-unread send does not trigger a Unix
# domain socket RST when the server responds and closes; it must itself stay
# bounded, or a sender that never stops writing would hang this connection
# forever instead of getting an error back.
_OVERSIZED_REQUEST_DRAIN_CAP_BYTES: Final[int] = SocketLimit.REQUEST_BUFFER_BYTES

# Per-read timeout while draining an oversized request (Plan 00466 N40 m5).
# The protocol has no length header, so silence this long reads as "the
# sender is done", not "still arriving" -- see `_drain_oversized_request`.
# Generous enough that a slow-but-still-sending peer is not cut off
# prematurely, short enough that the client is not left waiting long for
# its error response.
_OVERSIZED_REQUEST_DRAIN_PER_READ_TIMEOUT_SECONDS: Final[float] = 0.5

# Overall limit on draining one oversized request (Plan 00466 N40 review 2
# nit 1). The per-read timeout and the byte cap above still let a sender
# trickling a little just inside each read's timeout hold the connection for
# hours; a real client has sent everything long before this.
_OVERSIZED_REQUEST_DRAIN_TOTAL_SECONDS: Final[float] = 2.0

# The drain's clock, named so a test can drive it without touching the
# monotonic clock asyncio itself runs on.
_drain_clock = time.monotonic


@runtime_checkable
class _ChunkReader(Protocol):
    """What the drain needs of a stream: ``asyncio.StreamReader.read``."""

    async def read(self, n: int = -1) -> bytes: ...


#: The wire event name PreToolUse requests carry (`EventID.PRE_TOOL_USE`'s
#: `wire_key.value`, and what ``event_json_key`` is set to for the
#: ``pre-tool-use.sock`` listener -- see the ``wired_event_metas()`` loop
#: that builds ``partial(self._handle_event_client, meta.wire_key.value)``).
#: A plain string rather than importing ``EventID`` here: the two failure
#: paths below run before ANY parsing of the payload, so nothing else in
#: this module needs the full event-metadata machinery for this one check.
_PRE_TOOL_USE_WIRE_KEY: Final[str] = "PreToolUse"

#: The wire event name the status-line socket carries (`EventID.STATUS_LINE`).
_STATUS_WIRE_KEY: Final[str] = "Status"


def _raw_text_reply(response: dict[str, Any]) -> bytes:
    """The bytes a raw-text Status request is answered with (issue #131).

    The ``RawTextReply.SENTINEL`` byte, then exactly what init.sh's python
    rung prints: the ``text`` plus a newline, or for an error response
    ``⚠️ ERROR: <msg>``, or for a reply with no usable text ``⚠️ NO STATUS
    DATA``. The shell client cannot parse JSON, so the daemon renders those
    lines itself; the sentinel lets the client tell this reply from the JSON a
    daemon that predates raw mode sends. An EMPTY reply is therefore a
    protocol fault, which the client reports loudly.
    """
    text = response.get("text")
    if response.get("error"):
        line = RawTextReply.ERROR_PREFIX + str(response["error"])
    elif isinstance(text, str) and text:
        line = text
    else:
        line = RawTextReply.NO_STATUS_DATA
    return (RawTextReply.SENTINEL + line + "\n").encode()


#: Reason text for a transport-level PreToolUse deny (Plan 00466 N40 review 2
#: MA3): a malformed/oversized/undecodable payload, or an uncaught exception,
#: on the per-event socket used to answer `{}` -- indistinguishable from a
#: real judged "allow, nothing to add" verdict to whatever reads it next (the
#: relay, or a direct per-event-socket client). Neither the legacy socket
#: (m5) nor the python transport (M1/N25) has ever fabricated that ambiguity;
#: this closes the one remaining rung that did. The restart it names follows
#: in ``_pre_tool_use_transport_deny_response``: this install's launcher by
#: absolute path, never a project-root ``bin/hooks-daemon`` that in a client
#: project is the project's own (Plan 00466 round 3, m-A).
_TRANSPORT_FAIL_CLOSED_REASON: Final[str] = (
    "BLOCKED [transport-fail-closed]: the daemon could not produce a verdict "
    "for this request (payload could not be read, or an internal error "
    "occurred mid-dispatch). Denying out of caution -- this does not mean "
    "the action itself is unsafe. "
)
#: Followed by the exempt restart init.sh's carve-out accepts.
_TRANSPORT_RECOVERY_COMMAND: Final[str] = "If the daemon is wedged, run: "
#: When no launcher is known to recover this project (Plan 00466 round 4).
_TRANSPORT_RECOVERY_UNKNOWN: Final[str] = (
    "No daemon command is exempt from this deny: this daemon's root is not a "
    "daemon install of its project, so no launcher is known to recover it. A "
    "human must restart the daemon with the ! prefix."
)


def _pre_tool_use_response_looks_valid(data: object) -> bool:
    """True when ``data`` is one of PreToolUse's two legitimate response
    shapes: ``{}`` (a real ALLOW with nothing to say -- ``HookResult.to_json``'s
    documented empty-response case) or a dict with a ``hookSpecificOutput`` key
    whose ``permissionDecision``, if present, is one of the four known values.

    Server-side twin of ``init.sh``'s ``_pretooluse_response_looks_valid``
    (Plan 00466 N24 review 3 MA2): a client on the relay rung never re-parses
    the daemon's JSON, it only pumps bytes, so any non-empty response used to
    pass straight through -- including ``{"error": "..."}`` from an
    ``invalid_request``/``input_validation_failed`` path, and a malformed
    ``{"result": ...}`` envelope, none of which is a judged PreToolUse
    verdict. The python rung already refuses these; this makes the daemon
    itself refuse to emit them on the PreToolUse wire in the first place, so
    every consumer -- relay, nc, or a client dialling the socket directly --
    gets the same guarantee.
    """
    if not isinstance(data, dict):
        return False
    if data == {}:
        return True
    hso = data.get("hookSpecificOutput")
    if not isinstance(hso, dict):
        return False
    decision = hso.get("permissionDecision")
    return decision is None or decision in ("allow", "deny", "ask", "defer")


def _pre_tool_use_transport_deny_response() -> dict[str, Any]:
    """A genuine PreToolUse DENY, in the same shape
    ``HookResult._format_pre_tool_use_response`` emits for a real judged
    deny -- never the ambiguous ``{}`` a transport failure used to answer.
    """
    restart = recovery_command("restart")
    recovery = (
        _TRANSPORT_RECOVERY_UNKNOWN if restart is None else _TRANSPORT_RECOVERY_COMMAND + restart
    )
    return {
        "hookSpecificOutput": {
            "hookEventName": _PRE_TOOL_USE_WIRE_KEY,
            "permissionDecision": "deny",
            "permissionDecisionReason": _TRANSPORT_FAIL_CLOSED_REASON + recovery,
        }
    }


def _peer_pid(writer: asyncio.StreamWriter) -> tuple[int | None, str | None]:
    """The pid of the process on the other end of a Unix socket, or why it is unknown.

    The pid comes from ``SO_PEERCRED`` (Linux). Where the OS has no
    ``SO_PEERCRED`` or the query fails, the pid is None and the reason says why.
    The kernel reports pid 0 for a peer in another PID namespace; that is
    returned as is, and the callers treat a non-positive pid as unusable.
    """
    peercred = getattr(socket, "SO_PEERCRED", None)
    sock = writer.get_extra_info("socket")
    if peercred is None or sock is None:
        return None, "no SO_PEERCRED on this connection"
    try:
        raw = sock.getsockopt(socket.SOL_SOCKET, peercred, struct.calcsize("3i"))
        pid: int = struct.unpack("3i", raw)[0]
    except (OSError, struct.error, TypeError) as exc:
        return None, f"SO_PEERCRED query failed: {exc}"
    return pid, None


#: A :func:`process_environ` result: ``(environ, None)`` or ``(None, why)``.
_PeerEnviron = tuple[dict[str, str] | None, str | None]


def _read_peer_environ(peer: tuple[int | None, str | None]) -> _PeerEnviron | None:
    """Read the connected peer's environment once, for every stamp that needs it (Plan 00652 H4).

    The hostname and teamchat stamps both read ``/proc/<pid>/environ``; one read
    per connection serves both. None for an unknown or non-positive pid, which
    leaves each stamp's own handling of that case (and its log line) unchanged.
    """
    pid = peer[0]
    if pid is None or pid <= 0:
        return None
    return process_environ(pid)


def _peer_hostname(
    writer: asyncio.StreamWriter,
    peer: tuple[int | None, str | None] | None = None,
    peer_environ: _PeerEnviron | None = None,
) -> PeerHostname:
    """The hostname override of the process on the other end of a Unix socket.

    The peer's pid comes from :func:`_peer_pid` (or the already-queried ``peer``),
    then its environment is read, unless ``peer_environ`` already holds that read.
    Where the pid is unknown, or the kernel reports pid 0 (a peer in another PID
    namespace), the result is unreadable and says why.
    """
    pid, reason = peer if peer is not None else _peer_pid(writer)
    if pid is None:
        return PeerHostname(unreadable_because=reason)
    if peer_environ is not None:
        return peer_hostname_from_environ(*peer_environ)
    return hostname_override_of_process(pid)


def _set_peer_pid(hook_input: Any, pid: int | None, reason: str | None = None) -> None:
    """Replace the payload's ``hooks_daemon_peer_pid`` with the connection's own (Plan 00470 Task 6.4).

    Claude Code never sends this field and the only thing a forged value could do
    is exempt a session from its crons, so whatever the caller supplied is
    removed first and only the pid the kernel reports for the connection is
    stamped. An unknown or non-positive pid stamps nothing, which leaves the
    session holding the crons as before.
    """
    if not isinstance(hook_input, dict):
        return
    hook_input.pop(HookInputField.PEER_PID, None)
    if pid is None:
        logger.debug("No peer pid stamped: %s", reason)
    elif pid > 0:
        hook_input[HookInputField.PEER_PID] = pid


def _stamp_peer_pid(
    hook_input: Any,
    writer: asyncio.StreamWriter,
    peer: tuple[int | None, str | None] | None = None,
) -> None:
    """Stamp the connected hook process's pid on a payload (Plan 00470 Task 6.4).

    Only the pid is recorded here; the ``/proc`` walk that groups threads of one
    Claude Code session happens lazily, in the cron handlers, and only when a
    project declares ``persistent_crons``.
    """
    pid, reason = peer if peer is not None else _peer_pid(writer)
    _set_peer_pid(hook_input, pid, reason)


def _stamp_session_hostname(
    hook_input: Any,
    writer: asyncio.StreamWriter,
    peer: tuple[int | None, str | None] | None = None,
    peer_environ: _PeerEnviron | None = None,
) -> None:
    """Stamp the session's hostname override on an event-socket payload (Plan 00470 Task 6.1).

    ``persistent_crons`` jobs can carry ``hosts:``, matched against the hostname
    the SESSION exported. This process's environment is not the session's, and
    the relay (like ``nc``) copies bytes without parsing them, so the payload
    carries nothing. The connected process IS the hook, with the session's
    environment, so its override is read from it. A value already on the payload
    (the python transport stamps its own) is never overwritten, and a session
    that set neither variable stamps nothing.

    A peer whose credentials or environment cannot be read also stamps nothing,
    logged at debug: the hostname then resolves from the daemon's own
    environment, and only a ``hosts:``-scoped job's declaration depends on it.
    Failing the event over it would cost every other handler its verdict.
    """
    if not isinstance(hook_input, dict) or HookInputField.SESSION_HOSTNAME in hook_input:
        return
    hostname = _peer_hostname(writer, peer, peer_environ)
    if hostname.unreadable_because is not None:
        logger.debug("No session hostname stamped: %s", hostname.unreadable_because)
    if hostname.override is not None:
        hook_input[HookInputField.SESSION_HOSTNAME] = hostname.override


#: Session environment variable -> payload field, for the teamchat role probe.
_TEAMCHAT_STAMPS: tuple[tuple[str, str], ...] = (
    (TEAMCHAT_RUNTIME_ENV_VAR, HookInputField.TEAMCHAT_RUNTIME),
    (TEAMCHAT_KIT_ENV_VAR, HookInputField.TEAMCHAT_KIT),
)


def _stamp_teamchat_signals(
    hook_input: Any,
    peer: tuple[int | None, str | None],
    peer_environ: _PeerEnviron | None = None,
) -> None:
    """Stamp the session's teamchat signals on an event-socket payload (Plan 00631 Task 2.2).

    Same reason and route as :func:`_stamp_session_hostname`: the relay copies
    bytes, so the connected hook process's environment (the session's) is read.
    Only the two named variables are kept.

    The pair comes from ONE source (review F7), so a kit from one place is never
    combined with a runtime from another. A readable peer environment is
    authoritative and supplies both fields: a non-blank value replaces the
    payload's, a blank or missing one removes it. When the peer pid is unknown
    or its environment unreadable (debug log), the payload's pair stands as
    sent; with none, the role probe reads the session as in no team.
    """
    if not isinstance(hook_input, dict):
        return
    pid = peer[0]
    if pid is None or pid <= 0:
        return
    environ, reason = peer_environ if peer_environ is not None else process_environ(pid)
    if environ is None:
        logger.debug("No teamchat signals stamped: %s", reason)
        return
    for variable, field in _TEAMCHAT_STAMPS:
        value = environ.get(variable, "").strip()
        if value:
            hook_input[field] = value
        else:
            hook_input.pop(field, None)


def _stamp_session_path(hook_input: Any, peer_environ: _PeerEnviron | None) -> None:
    """Stamp the session's PATH on a hook payload, from either socket (GitHub #825).

    The daemon's own PATH is whatever started it, not the session's, and the
    relay copies bytes without parsing them, so the connected hook process's
    environment (the session's) is read. Whatever the caller put in the field
    is removed first: only a PATH the kernel-identified peer actually holds is
    stamped. An unreadable peer, or one with no PATH, stamps nothing and the
    lint gates fall back to their own search.
    """
    if not isinstance(hook_input, dict):
        return
    hook_input.pop(HookInputField.SESSION_PATH, None)
    environ = peer_environ[0] if peer_environ is not None else None
    if environ is None:
        return
    value = environ.get("PATH", "")
    if value:
        hook_input[HookInputField.SESSION_PATH] = value


def redacted_blocking_response(response_json: str) -> str:
    """Prepare a blocking response for the DEBUG log: redacted, then truncated.

    Plan 00201 closed four secret-leak vectors (payload capture, the router's
    PreToolUse dump, the front controller's error log, transcript archives).
    This was the fifth and it survived the pass.

    The response is NOT safe by construction. ``sensitive_content`` keeps the
    matched term out of its own deny reason on purpose — but every other
    blocking handler quotes the offending content back so the block is
    actionable (``error_hiding_blocker`` and ``security_antipattern`` both echo
    the matched line). A secret pasted into a Write that one of those denies
    therefore reached this log verbatim.

    Redaction runs BEFORE truncation, deliberately: cutting first and redacting
    the window would let a term straddling the boundary leave its head behind,
    and half a credential in a log is still a credential in a log.
    """
    try:
        terms = get_active_secret_terms()
    except SecretWordListUnreadableError as exc:
        # No terms to redact with, so none of the response may be logged.
        logger.warning("Withholding a blocking response from the log: %s", exc)
        return WITHHELD_PLACEHOLDER
    if not terms:
        return response_json[:BLOCKING_RESPONSE_LOG_CHARS]

    # Redact a WINDOW, not the whole response. Redaction cost is linear in
    # length — measured at 0.94ms for 8KB, 8.2ms for 64KB and 30ms for 256KB
    # with 12 terms — and a SessionStart response carrying the full resident
    # guidance is comfortably in that top bracket. Redacting all of it to log
    # its first 1000 characters made every such response pay for text that was
    # discarded a line later.
    #
    # The window is the log limit plus the longest term: any term STARTING
    # before the limit ends inside the window, so it is redacted whole.
    #
    # The log keeps the characters taken from the response before the limit,
    # with the placeholder of each term that starts before it.
    window = BLOCKING_RESPONSE_LOG_CHARS + max(len(term) for term in terms)
    windowed = response_json[:window]
    # Built from the window and the constant placeholder only: the terms
    # decide which indices are kept, never which characters are emitted.
    source = windowed + REDACTED_PLACEHOLDER
    kept: list[int] = []
    for index in redaction_index_map(windowed, terms):
        if BLOCKING_RESPONSE_LOG_CHARS <= index < len(windowed):
            break
        kept.append(index)
    return "".join(source[i] for i in kept[:BLOCKING_RESPONSE_LOG_CHARS])


def is_blocking_response(response: dict[str, Any]) -> bool:
    """True when ``response`` actually blocks or interrupts the user.

    Read STRUCTURALLY, from the field each event type states its decision in
    (Claude Code's contract, mirrored in ``core/response_schemas.py``):

    - PreToolUse -> ``hookSpecificOutput.permissionDecision``
    - PostToolUse / Stop / SubagentStop / UserPromptSubmit -> ``decision``
    - PermissionRequest -> ``hookSpecificOutput.decision.behavior``

    The predecessor was a substring test over the SERIALISED response —
    ``"deny" in response_json or "block" in response_json or
    "permissionDecision" in response_json`` — which matched any response whose
    text merely contained those letters. The status line does: it reports how
    many handlers are blocking (`🛡️ 1 blocks`), so every render, roughly three
    a second, was written to the log labelled "BLOCKING RESPONSE". That is how
    an account name came to sit in a log about blocking decisions. Handler
    guidance explaining what gets DENIED tripped it just as easily.

    ``ask`` counts alongside ``deny``: it interrupts the user just as a block
    does, and a log of interruptions that omitted it would be misleading.

    Never raises. This decides whether to write a DEBUG line, and a log
    predicate that could throw would take dispatch down with it — so a
    malformed shape is simply not blocking.
    """
    if response.get("decision") == _DECISION_BLOCK:
        return True

    hook_specific = response.get("hookSpecificOutput")
    if not isinstance(hook_specific, dict):
        return False

    if hook_specific.get("permissionDecision") in _INTERRUPTING_DECISIONS:
        return True

    nested = hook_specific.get("decision")
    if isinstance(nested, dict):
        return bool(nested.get("behavior") in _INTERRUPTING_DECISIONS)
    return False


def log_blocking_response(response_json: str, debug_enabled: bool) -> None:
    """Log a blocking response at DEBUG, redacting only if it will be emitted.

    The guard is load-bearing, not defensive. ``logger.debug(fmt, expensive(x))``
    evaluates ``expensive(x)`` EAGERLY — logging skips the formatting of a
    discarded record, never the evaluation of its arguments. Redaction was
    measured at ~0.97ms on an 8KB response with 12 terms configured, against a
    daemon-side dispatch budget of ~1.8ms, so calling it unconditionally would
    have added roughly half again to every deny/block response at INFO level to
    produce a string that is then thrown away.

    ``debug_enabled`` is passed in rather than read here so the decision is
    testable without reaching into logging internals.
    """
    if not debug_enabled:
        return
    logger.debug("BLOCKING RESPONSE: %s", redacted_blocking_response(response_json))


_LOG_NO_LOGS_AVAILABLE = "No logs available - daemon not initialised"
_LOG_INVALID_LEVEL_PREFIX = "Invalid log level: "


# Log/exception messages (Plan 00127). Named to avoid magic strings.
_LOG_LIVE_SOCKET_REUSE = (
    "Socket %s is owned by a live daemon; refusing to unlink (reuse existing instance)"
)
_LOG_UNLINK_STALE_SOCKET = "Removing stale socket: %s"
_LOG_LIVE_PID_REUSE = (
    "Daemon already running with PID %d on a live socket; refusing to overwrite PID file"
)
_ERR_DAEMON_ALREADY_RUNNING = (
    "A live daemon already owns socket {socket}; reusing existing instance"
)
_LOG_PROBE_INDETERMINATE = (
    "Liveness probe of socket %s was indeterminate (%s); treating incumbent as "
    "LIVE and refusing to unlink (Plan 00127 fail-safe)"
)
# Suffix appended to the socket path to form the start-serialisation lock file
# (Plan 00127, Finding 3). The lock makes the probe->unlink->bind critical
# section atomic so near-simultaneous same-root starts cannot both observe a
# socket as not-live and race to unlink a freshly-bound peer.
_START_LOCK_SUFFIX = ".start.lock"
# How often hold_start_lock retries a lock another process holds (seconds).
_START_LOCK_POLL_SECONDS = 0.05
# Name, in a project's untracked directory, of the lock a start holds from its
# launch until its daemon serves. Outside the stale-file reaper's "daemon-"
# prefix: an unlinked lock excludes nobody.
_LAUNCH_LOCK_NAME = "daemon.launch.lock"
# Most bytes of the launch lock's pid text read; a pid is far shorter.
_PID_TEXT_MAX_BYTES = 64
# The kernel's table of file locks (Linux), one lock per line.
_PROC_LOCKS = Path("/proc/locks")
# The lock type /proc/locks names an flock by.
_FLOCK_TYPE = "FLOCK"
# Field positions in a /proc/locks line: "1: FLOCK ADVISORY WRITE <pid> <maj>:<min>:<ino> 0 EOF".
# A process waiting on a lock has its own line, with "->" at _LOCK_TYPE_FIELD.
_LOCK_TYPE_FIELD = 1
_LOCK_PID_FIELD = 4
_LOCK_FILE_FIELD = 5


class StartLockTimeout(RuntimeError):
    """The start lock stayed held for the whole wait."""


def start_lock_path(socket_path: Path) -> Path:
    """Sibling lock-file path used to serialise concurrent same-root starts."""
    return socket_path.with_name(socket_path.name + _START_LOCK_SUFFIX)


def _owner_uid(path: Path) -> str:
    """The uid owning ``path``, or why it cannot be read, for a message."""
    try:
        return str(os.lstat(path).st_uid)
    except OSError as exc:
        return f"unknown ({exc.strerror})"


def _open_start_lock(socket_path: Path) -> int:
    """Open (creating) the start lock beside ``socket_path``; returns its fd."""
    return _open_lock_file(start_lock_path(socket_path))


def _open_lock_file(lock_path: Path) -> int:
    """Open (creating) the lock file ``lock_path``; returns its fd.

    Refuses a symlink (Plan 00466 round 4, Sh-C): ``O_CREAT`` through a link
    planted at the lock path would create or open the file it points at. The
    lock must also be a regular file, which ``O_NOFOLLOW`` alone does not
    promise.

    The lock is created ``0600``, so only its owner (and root) can open it
    (round 5, Sh-E). That is deliberate: a lock another user can open is one
    another user can hold, and every start would then wait on them. A
    second user sharing the untracked directory (a host beside a container
    that is not root) therefore cannot take it; that open fails with a
    ``PermissionError`` naming both users, and every caller fails closed on
    it: a start does not run, and nothing is removed.

    Raises:
        PermissionError: the lock belongs to a user this one cannot open it as.
        OSError: the lock could not be opened, or is not a regular file.
    """
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(str(lock_path), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    except PermissionError as exc:
        raise PermissionError(
            exc.errno,
            f"the start lock belongs to uid {_owner_uid(lock_path)}, and uid "
            f"{os.geteuid()} cannot open it; a daemon of another user shares this "
            "directory, and only its user (or root) can start or clean up after it",
            str(lock_path),
        ) from exc
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise OSError(errno.EINVAL, "the start lock is not a regular file", str(lock_path))
    return fd


@contextlib.contextmanager
def hold_start_lock(socket_path: Path, timeout_seconds: float) -> Iterator[None]:
    """Hold the start lock a daemon start holds across probe, unlink and bind.

    For a caller outside the daemon that must not judge or remove the socket
    or PID file while a start is part-way through them (Plan 00466 round 3,
    m-B). Waits up to ``timeout_seconds`` for a holder to finish.

    Raises:
        StartLockTimeout: the lock was still held when the wait ran out.
    """
    lock_fd = _open_start_lock(socket_path)
    try:
        _flock_within(lock_fd, start_lock_path(socket_path), timeout_seconds)
        try:
            yield
        finally:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
    finally:
        os.close(lock_fd)


def _flock_within(lock_fd: int, lock_path: Path, timeout_seconds: float) -> None:
    """Lock ``lock_fd`` exclusively, waiting up to ``timeout_seconds`` for a holder.

    Raises:
        StartLockTimeout: the lock was still held when the wait ran out.
    """
    deadline = time.monotonic() + timeout_seconds
    while True:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise StartLockTimeout(
                    f"the lock {lock_path} stayed held for {timeout_seconds:g}s"
                ) from None
            time.sleep(_START_LOCK_POLL_SECONDS)


def launch_lock_path(project_path: Path) -> Path:
    """The lock every start of ``project_path`` holds from its launch until its daemon serves.

    One per project, whatever socket a start uses (review 9, DR-4):
    single-daemon enforcement picks the daemons it stops by project root,
    so a start on any socket must hold off every other start's enforcement.
    """
    return get_untracked_dir(project_path) / _LAUNCH_LOCK_NAME


class LaunchLock:
    """The lock a start holds from its launch until its daemon serves.

    Plan 00466 lifecycle round 8b: while a start is under way no other
    start is launched, and so no single-daemon enforcement runs against the
    daemon still starting. ``cmd_start`` takes it before it looks for a
    daemon, and the daemon it forks inherits it and releases it once it
    serves. The kernel releases it when every holder has exited, so a lock
    that can be taken proves the start before it has finished or died. The
    daemon writes its pid into the file, which ``stop`` proves before it
    ends a start that never finishes.
    """

    def __init__(self, fd: int, path: Path) -> None:
        self._fd: int | None = fd
        self.path = path

    @classmethod
    def take(cls, path: Path, timeout_seconds: float) -> Self:
        """Take the launch lock ``path``, waiting on a start under way.

        Raises:
            StartLockTimeout: a start still held it when the wait ran out.
            OSError: the lock could not be opened.
        """
        fd = _open_lock_file(path)
        try:
            _flock_within(fd, path, timeout_seconds)
            # A pid left by an earlier start names no holder of this one.
            os.ftruncate(fd, 0)
        except BaseException:
            os.close(fd)
            raise
        return cls(fd, path)

    def name_holder(self) -> None:
        """Record this process, the starting daemon, as the holder."""
        if self._fd is None:
            return
        os.ftruncate(self._fd, 0)
        os.pwrite(self._fd, f"{os.getpid()}\n".encode("ascii"), 0)

    def release(self) -> None:
        """End the start: unlock for every holder, and close."""
        if self._fd is None:
            return
        fcntl.flock(self._fd, fcntl.LOCK_UN)
        self.close()

    def close(self) -> None:
        """Close this process's copy; a forked holder keeps the lock."""
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None


@dataclass(frozen=True)
class StartUnderWay:
    """A start holds the launch lock.

    ``pid`` is the daemon it named, if any. Before it names one, ``holder``
    is the one process the kernel's lock table shows holding the lock,
    which is the launcher before it forks (review 9, DR-5), or None where
    that cannot be told. Neither is proven to be a daemon; ``stop`` proves
    it before it signals.

    ``written_at`` is when the lock was last written. The holder takes it,
    and the daemon names itself, after each has started, so a process that
    started later holds a pid reused since (review 10, R10-3).
    """

    pid: int | None
    written_at: float
    holder: int | None = None


def start_under_way(path: Path) -> StartUnderWay | None:
    """The start holding the launch lock ``path``, or None when none does.

    Raises:
        OSError: the lock could not be opened, so nothing is known.
    """
    # Read while the lock is held against us: the holder's pid, or nothing
    # before its daemon names itself. Stop still proves it before a signal.
    fd = _open_lock_file(path)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            # The time before the text: a pid named in between is judged
            # against an older time, which only refuses more.
            written_at = os.fstat(fd).st_mtime
            text = os.pread(fd, _PID_TEXT_MAX_BYTES, 0).decode("ascii", errors="replace")
            named = parse_pid_text(text)
            if named is not None:
                return StartUnderWay(pid=named, written_at=written_at)
            try:
                holder: int | None = _lock_holder(fd)
            except _LockHolderUnknown as unknown:
                log_and_continue(
                    logger,
                    unknown,
                    reason="the launch lock's holder identity cannot be read and is recorded as None ('holder unknown'); the lock itself is still honoured",
                    level=logging.INFO,
                )
                holder = None
            return StartUnderWay(pid=None, written_at=written_at, holder=holder)
        fcntl.flock(fd, fcntl.LOCK_UN)
        return None
    finally:
        os.close(fd)


class _LockHolderUnknown(Exception):
    """The lock table names no one process holding the launch lock."""


def _lock_holder(fd: int) -> int:
    """The one process the kernel's lock table shows holding ``fd``'s file.

    ``/proc/locks`` names an flock by the pid that took it and its file by
    inode. Its device is the superblock's, which a btrfs subvolume's
    ``stat`` does not report, so only the inode is matched there; each
    candidate must then hold this very file open, matched by device and
    inode through its own fd table. A taker that has exited, or a process
    in another pid namespace, names no holder here.

    Returns:
        The holder's pid.

    Raises:
        _LockHolderUnknown: there is no lock table, or not exactly one such
            process.
    """
    try:
        table = _PROC_LOCKS.read_text(encoding="ascii", errors="replace")
    except OSError as exc:
        raise _LockHolderUnknown(f"cannot read {_PROC_LOCKS} ({exc})") from exc
    target = os.fstat(fd)
    candidates: set[int] = set()
    for line in table.splitlines():
        fields = line.split()
        if len(fields) <= _LOCK_FILE_FIELD or fields[_LOCK_TYPE_FIELD] != _FLOCK_TYPE:
            continue
        if fields[_LOCK_FILE_FIELD].rpartition(":")[2] != str(target.st_ino):
            continue
        pid = parse_pid_text(fields[_LOCK_PID_FIELD])
        if pid is not None:
            candidates.add(pid)
    holders = {pid for pid in candidates if _holds_open(pid, target)}
    if len(holders) != 1:
        raise _LockHolderUnknown(f"candidates {sorted(candidates)}")
    return holders.pop()


def _holds_open(pid: int, target: os.stat_result) -> bool:
    """True when ``pid`` has the file ``target`` describes open."""
    try:
        descriptors = list(Path(f"/proc/{pid}/fd").iterdir())
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason="a process whose open files cannot be listed (gone or denied) is reported as not holding the file, since nothing shows that it does",
            level=logging.DEBUG,
        )
        return False
    for descriptor in descriptors:
        try:
            opened = descriptor.stat()
        except OSError as exc:
            # Closed since it was listed, or not a file: not this one.
            log_and_continue(
                logger,
                exc,
                reason="the descriptor closed since it was listed or is not a file, so it is not the one sought",
                level=logging.DEBUG,
            )
            continue
        if (opened.st_dev, opened.st_ino) == (target.st_dev, target.st_ino):
            return True
    return False


def remove_stale_pid_file(pid_path: Path, socket_path: Path, seen: str) -> bool:
    """Remove a PID file that names no live process, under the start lock.

    ``init.sh``'s ``is_daemon_running`` calls this for a file whose pid it
    found gone, or whose text is corrupt (Plan 00466 round 4, Sh-A, Sh-B), and
    single-daemon enforcement for one it read (N204). A daemon start writes
    its pid while holding the same lock, so under it the file goes only
    while it still holds exactly ``seen`` and that names no live process.
    Another user's process is live: ``kill(pid, 0)`` is refused, not failed.
    A lock that cannot be taken or opened leaves the file.

    Returns:
        True when the file was removed.
    """
    try:
        with hold_start_lock(socket_path, Timeout.FILE_LOCK):
            try:
                current = pid_path.read_text()
            except FileNotFoundError:
                return False
            if current.rstrip("\n") != seen:
                logger.info("PID file %s changed since it was read; leaving it", pid_path)
                return False
            pid = parse_pid_text(seen)
            if pid is not None and is_pid_alive(pid):
                return False
            pid_path.unlink()
            return True
    except StartLockTimeout as exc:
        log_and_continue(
            logger,
            exc,
            reason="a daemon start holds the start lock, so the stale PID file is left in place and False is reported; removing it now would race that start",
        )
        return False
    except (OSError, UnicodeDecodeError) as exc:
        log_and_continue(
            logger,
            exc,
            reason="the stale PID file could not be removed under the start lock; False is reported and the next start retries the removal",
        )
        return False


def remove_dead_socket(socket_path: Path) -> bool:
    """Remove ``socket_path`` only when, under the start lock, it is DEFINITIVELY not live.

    The rule ``cmd_stop``'s release follows (Plan 00466 N205): a start holds
    the lock across its probe, unlink and bind, and a socket whose liveness
    is indeterminate may be a busy daemon's.

    Returns:
        True when the socket was removed.
    """
    try:
        with hold_start_lock(socket_path, Timeout.FILE_LOCK):
            if _socket_liveness_sync(socket_path) is not _SocketLiveness.NOT_LIVE:
                logger.info("Socket %s is not provably dead; leaving it", socket_path)
                return False
            socket_path.unlink(missing_ok=True)
            return True
    except StartLockTimeout as exc:
        log_and_continue(
            logger,
            exc,
            reason="a daemon start holds the start lock, so the socket is left in place and False is reported; removing it now would race that start",
        )
        return False
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason="the socket could not be removed under the start lock; False is reported and the next start retries the removal",
        )
        return False


class _SocketLiveness(enum.Enum):
    """Three-state outcome of a Unix-socket liveness probe (Plan 00127).

    Collapsing every failure to a boolean ``not-live`` was unsafe: a transient
    ``OSError`` (e.g. EMFILE/EACCES from the *client* socket fd, before any
    connect) or a probe timeout against a momentarily-busy-but-healthy daemon
    would be read as ``stale, safe to unlink`` and steal a live socket. We
    therefore distinguish a DEFINITIVE not-listening signal from an
    INDETERMINATE one and never unlink on the latter.
    """

    LIVE = "live"
    """A listener accepted the probe connection — a daemon definitively owns it."""

    NOT_LIVE = "not_live"
    """Definitive proof nobody is listening: ConnectionRefusedError / FileNotFoundError."""

    INDETERMINATE = "indeterminate"
    """Probe could not decide (timeout, fd exhaustion, EACCES, ENOTSOCK, …).

    Treated as LIVE for safety: the caller must NOT unlink on this outcome.
    """


class DaemonAlreadyRunningError(Exception):
    """Raised when start would steal a live incumbent daemon's socket/PID.

    Plan 00127 (Decision 1 — REUSE): a second start that finds a LIVE, HEALTHY
    same-root daemon must reuse it rather than unlink its socket or clobber its
    PID file. The forked-daemon child treats this as a benign reuse (exit 0).
    """


async def _probe_socket_liveness(path: Path) -> _SocketLiveness:
    """Probe whether a daemon is actively listening on ``path`` (Plan 00127).

    Connects to the Unix socket and immediately closes — a pure liveness check
    with no side effects on the incumbent (an empty/closed connection makes the
    server's _handle_client read b'' and return without dispatch).

    Returns a three-state outcome so the caller can require a DEFINITIVE
    not-live signal before unlinking:
      - ``NOT_LIVE``  — ConnectionRefusedError (socket file exists, nobody
        listening — classic orphaned socket of a dead daemon) or
        FileNotFoundError (path does not exist). Safe to unlink.
      - ``LIVE``      — a listener accepted the connection.
      - ``INDETERMINATE`` — TimeoutError (a listener may exist but did not
        accept within the budget — could be a healthy-but-busy daemon whose
        event loop is mid-dispatch on a large request) OR any other ``OSError``
        (EMFILE/ENFILE from the *client* socket fd under fd exhaustion *before*
        any connect, EACCES, ENOTSOCK, ECONNRESET, …). The caller MUST NOT
        unlink on this outcome — doing so would steal a live socket.
    """
    try:
        _reader, writer = await asyncio.wait_for(
            asyncio.open_unix_connection(path=str(path)),
            timeout=Timeout.SOCKET_LIVENESS_PROBE_SEC,
        )
    except (ConnectionRefusedError, FileNotFoundError):
        return _SocketLiveness.NOT_LIVE
    except TimeoutError:
        # Not a definitive not-listening signal: could be a busy-but-live daemon.
        return _SocketLiveness.INDETERMINATE
    except OSError as exc:
        # N86: past the kernel's sun_path size Python refuses before any connect
        # ("AF_UNIX path too long", no errno). Nothing can be bound at such a
        # path, so nothing is listening: definitive, unlike EMFILE/EACCES.
        if exc.errno is None and socket_path_overflow(path) > 0:
            return _SocketLiveness.NOT_LIVE
        # Transient resource exhaustion in THIS process etc. Fail safe.
        return _SocketLiveness.INDETERMINATE
    else:
        writer.close()
        # The connect already proved a listener; a peer that resets or breaks the
        # pipe while we close (an OSError) does not change that verdict.
        with contextlib.suppress(OSError):
            await writer.wait_closed()
        return _SocketLiveness.LIVE


async def _probe_socket_live(path: Path) -> bool:
    """Boolean liveness convenience wrapper over :func:`_probe_socket_liveness`.

    Returns True only for a DEFINITIVE ``LIVE`` outcome. Callers that must make
    an unlink decision should use :func:`_probe_socket_liveness` directly and
    require a ``NOT_LIVE`` (not merely ``not LIVE``) result before unlinking.
    """
    return await _probe_socket_liveness(path) is _SocketLiveness.LIVE


def _socket_is_live(path: Path) -> bool:
    """Synchronous wrapper over :func:`_probe_socket_live`.

    For callers OUTSIDE the daemon's event loop (cli.cmd_start parent process,
    enforcement). When invoked from WITHIN a running event loop, the socket has
    already been liveness-gated by the caller (``HooksDaemon.start`` probes and
    short-circuits a live socket before ``_write_pid_file`` runs), so this
    returns False rather than raising ``RuntimeError`` from a nested
    ``asyncio.run``.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        # No running loop — safe to drive a fresh event loop for the probe.
        return asyncio.run(_probe_socket_live(path))
    # A loop is already running: the socket was gated upstream as not-live.
    return False


def _socket_liveness_sync(path: Path) -> _SocketLiveness:
    """Synchronous THREE-STATE probe for callers OUTSIDE the event loop.

    The parent ``cli.cmd_start`` process must distinguish a DEFINITIVE
    ``NOT_LIVE`` (safe to unlink) from an ``INDETERMINATE`` outcome (timeout
    against a healthy-but-busy incumbent, or transient fd exhaustion in THIS
    process) — the boolean :func:`_socket_is_live` collapses both to False and
    would let the parent unlink a live-but-busy daemon's socket (Plan 00127
    Finding, re-review). Inside a running loop the socket has already been
    liveness-gated upstream, so report ``INDETERMINATE`` (never unlink).
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        # No running loop — safe to drive a fresh event loop for the probe.
        return asyncio.run(_probe_socket_liveness(path))
    return _SocketLiveness.INDETERMINATE


#: The system action a daemon answers with the project it serves and its pid.
IDENTITY_ACTION: Final = "identity"


@dataclass(frozen=True)
class DaemonIdentity:
    """What a daemon answers it is: the project it serves, and its pid."""

    project_root: str
    pid: int


@dataclass(frozen=True)
class NoDaemonIdentity:
    """Why a socket proved no daemon identity: nothing it answered names one."""

    reason: str


def _parse_identity(line: bytes) -> DaemonIdentity | NoDaemonIdentity:
    """The identity a daemon's answer line carries, or why it carries none."""
    try:
        answer = json.loads(line)
    except ValueError as exc:
        return NoDaemonIdentity(f"the answer is not JSON ({exc}): {line[:80]!r}")
    result = answer.get("result") if isinstance(answer, dict) else None
    if not isinstance(result, dict):
        error = answer.get("error") if isinstance(answer, dict) else None
        return NoDaemonIdentity(f"the answer has no result: {error or line[:80]!r}")
    project_root, pid = result.get("project_root"), result.get("pid")
    if not isinstance(project_root, str) or type(pid) is not int:
        return NoDaemonIdentity(f"the answer names no project and pid: {result!r}")
    return DaemonIdentity(project_root=project_root, pid=pid)


async def _probe_daemon_identity(path: Path) -> DaemonIdentity | NoDaemonIdentity:
    """Ask the daemon on ``path`` who it is (Plan 00466 round 6, Sh-2).

    A listener accepting the connection proves only that something bound the
    path, which under the ``/tmp`` fallback another user can do first. Only
    the daemon's own answer names the project it serves. The connect and the
    answer are each bounded by ``SOCKET_LIVENESS_PROBE_SEC``.
    """
    request = {"event": "_system", "hook_input": {"action": IDENTITY_ACTION}}
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_unix_connection(path=str(path)),
            timeout=Timeout.SOCKET_LIVENESS_PROBE_SEC,
        )
    except (TimeoutError, OSError) as exc:
        return NoDaemonIdentity(f"cannot connect to {path}: {exc!r}")
    try:
        writer.write(json.dumps(request).encode() + b"\n")
        await writer.drain()
        line = await asyncio.wait_for(reader.readline(), timeout=Timeout.SOCKET_LIVENESS_PROBE_SEC)
    except (TimeoutError, OSError, ValueError) as exc:
        return NoDaemonIdentity(f"no answer on {path}: {exc!r}")
    finally:
        writer.close()
        with contextlib.suppress(OSError):
            await writer.wait_closed()
    return _parse_identity(line)


def daemon_socket_identity(path: Path) -> DaemonIdentity | NoDaemonIdentity:
    """Synchronous :func:`_probe_daemon_identity`, for callers outside the
    event loop. Inside one there is no answer to wait for."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(_probe_daemon_identity(path))
    return NoDaemonIdentity("an event loop is running here, so no answer can be awaited")


def _pid_file_points_at_live_process(pid_file_path: Path | None) -> bool:
    """Return True iff ``pid_file_path`` exists and names a live process.

    The PID-alive half of Plan 00127's both-stale unlink gate (PLAN.md line
    218): only when the PID file is absent/unreadable/dead AND the socket probe
    is a DEFINITIVE not-live may a socket be unlinked. A missing or malformed
    PID file is treated as "no live incumbent" (False).
    """
    if pid_file_path is None or not pid_file_path.exists():
        return False
    try:
        pid = parse_pid_text(pid_file_path.read_text())
    except (UnicodeDecodeError, OSError):
        return False
    if pid is None:
        return False
    try:
        os.kill(pid, 0)  # Signal 0 checks existence without delivering a signal.
    except ProcessLookupError:
        return False
    except PermissionError:
        # Process exists but is owned by another user — it IS alive.
        return True
    except OSError:
        return False
    return True


@runtime_checkable
class Controller(Protocol):
    """Protocol for controllers that can handle hook events."""

    def process_request(
        self, request_data: dict[str, Any], *, arrival_time: float | None = None
    ) -> dict[str, Any]:
        """Process a request and return response dict."""
        ...

    def get_health(self) -> dict[str, Any]:
        """Get health status."""
        ...

    def get_handlers(self) -> dict[str, list[dict[str, Any]]]:
        """Get registered handlers."""
        ...

    def get_mode(self) -> dict[str, Any]:
        """Get current daemon mode."""
        ...

    def set_mode(self, mode: DaemonMode, custom_message: str | None = None) -> bool:
        """Set daemon mode."""
        ...


@runtime_checkable
class LegacyController(Protocol):
    """Protocol for legacy FrontController."""

    def dispatch(self, hook_input: dict[str, Any]) -> HookResult:
        """Dispatch to handlers."""
        ...


def get_memory_logs(
    count: int | None = None,
    level: str | None = None,
    *,
    elide_arguments: bool = False,
) -> list[str]:
    """Get logs from memory buffer: the lines of :func:`read_memory_logs`."""
    return read_memory_logs(count, level, elide_arguments=elide_arguments)[0]


def read_memory_logs(
    count: int | None = None,
    level: str | None = None,
    *,
    elide_arguments: bool = False,
) -> tuple[list[str], int]:
    """Get logs from memory buffer, and how many of the level there have been.

    Args:
        count: Number of recent logs of the level to return (None = all)
        level: Minimum log level to filter by (None = all). From INFO upwards the lines
            come from a buffer that debug lines do not fill (GitHub #1214)
        elide_arguments: Render each record from its format string with the
            interpolated runtime values removed, for a caller that will
            PUBLISH the result (Plan 00403). A level filter narrows which records
            are returned and says nothing about what any one of them carries, so
            the two are independent.

    Returns:
        List of formatted log strings, and the number of records of the level written since
        the start. A message in place of lines counts as one line.
    """
    if _memory_log_handler is None:
        return [_LOG_NO_LOGS_AVAILABLE], 1

    # Filter by level if specified. Key off each record's REAL level
    # (record.levelno) rather than substring-scanning the rendered line —
    # otherwise a record whose MESSAGE happens to contain a bracketed level
    # token (e.g. a debug dump of "[ERROR]") would be misclassified
    # (Finding #46).
    threshold = logging.NOTSET
    if level is not None:
        normalised = level.upper()
        if normalised not in _VALID_LOG_LEVEL_NAMES:
            # Validate at this boundary rather than letting an unknown level
            # crash a socket request with an opaque ValueError (Finding #47).
            return [f"{_LOG_INVALID_LEVEL_PREFIX}{level!r}"], 1
        threshold = _LOG_LEVEL_NUMBERS[normalised]
    return _memory_log_handler.read(count, threshold=threshold, elide_arguments=elide_arguments)


async def close_listeners_within(
    servers: list[asyncio.Server],
    open_writers: set[asyncio.StreamWriter],
    grace_seconds: float,
    abort_wait_seconds: float = Timeout.DAEMON_ABORT_WAIT,
) -> int:
    """Close ``servers`` and wait ``grace_seconds`` for their connections, then abort the rest.

    ``Server.wait_closed()`` (3.12+) waits for every open connection with no
    deadline, and a client that never hangs up would hold a shutdown open past
    its draining marker. After the abort the listeners get ``abort_wait_seconds``
    to finish closing, so the whole call takes at most the sum of the two.
    Returns how many connections were aborted.
    """
    for server in servers:
        server.close()
    closed = asyncio.gather(*(server.wait_closed() for server in servers))
    try:
        await asyncio.wait_for(asyncio.shield(closed), timeout=grace_seconds)
    except TimeoutError:
        remaining = list(open_writers)
        logger.warning(
            "Shutdown drain aborted %d connection(s) still open after %.1fs",
            len(remaining),
            grace_seconds,
        )
        for writer in remaining:
            writer.transport.abort()
        try:
            await asyncio.wait_for(closed, timeout=abort_wait_seconds)
        except TimeoutError as e:
            log_and_continue(
                logger,
                e,
                reason=(
                    f"listeners still not closed {abort_wait_seconds:.1f}s after aborting "
                    f"{len(remaining)} connection(s); shutdown must finish inside its bound"
                ),
                level=logging.ERROR,
            )
        return len(remaining)
    return 0


async def _discard_unsecured_socket(server: asyncio.Server, path: Path) -> None:
    """Stop serving a per-event socket whose permissions could not be set.

    `asyncio` does not unlink a Unix socket file when its server closes, so
    closing alone would leave the path on disk carrying umask-derived
    permissions with nothing listening — the shape most likely to be mistaken
    for a working socket.

    The unlink is best-effort for the same reason the caller is: losing one
    event to the legacy socket is a far smaller failure than aborting the
    daemon's startup, and the commonest cause here is that a concurrently
    starting daemon already removed the events dir — which `missing_ok` treats
    as success because it IS the outcome we wanted.

    Args:
        server: The bound server to stop.
        path: The socket file to remove.
    """
    server.close()
    try:
        path.unlink(missing_ok=True)
    except OSError as e:
        log_and_continue(
            logger,
            e,
            reason=f"an unremovable unsecured socket {path} is already closed and listens to nothing; aborting daemon startup over it would lose far more than one event",
            level=logging.ERROR,
        )
    await server.wait_closed()


def get_log_count() -> int:
    """Get number of log records in memory buffer.

    Returns:
        Number of log records
    """
    if _memory_log_handler is None:
        return 0
    return _memory_log_handler.get_record_count()


def _utc_timestamp() -> str:
    """The current UTC time as an ISO-8601 string, to the second."""
    return datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class HooksDaemon:
    """Asyncio Unix socket server for hook request handling.

    Features:
    - Asyncio-based Unix socket server for IPC
    - Idle timeout monitoring with automatic shutdown
    - Graceful shutdown handling (SIGTERM, SIGINT)
    - PID file management with stale PID detection
    - Request timing metrics
    - Concurrent request handling
    - In-memory logging with stderr output for errors
    """

    __slots__ = (
        "_active_requests",
        "_arrivals",
        "_bound_socket_identity",
        "_deferred_startup",
        "_event_servers",
        "_event_socket_skips",
        "_idle_check_interval",
        "_input_validators",
        "_is_new_controller",
        "_open_writers",
        "_rss_check_interval",
        "_rss_reader",
        "_runtime_paths_released",
        "_serving",
        "_shutdown_requested",
        "_shutdown_task",
        "_start_lock_waiting",
        "_untracked_dir",
        "config",
        "controller",
        "deferred_startup_done",
        "last_activity",
        "server",
        "shutdown_event",
        "started_event",
    )

    def __init__(
        self,
        config: DaemonConfig,
        controller: Controller | LegacyController,
        idle_check_interval: int = 60,
        start_lock_waiting: Callable[[bool], None] | None = None,
        serving: Callable[[], None] | None = None,
        runtime_paths_released: Callable[[], None] | None = None,
        deferred_startup: Sequence[tuple[str, Callable[[], object]]] = (),
        untracked_dir: Path | None = None,
        rss_reader: RssReader = current_rss_mib,
        rss_check_interval: float = RSS_CHECK_INTERVAL_SECONDS,
    ) -> None:
        """Initialise hooks daemon.

        Args:
            config: Daemon configuration
            controller: Controller for request dispatch (new or legacy)
            idle_check_interval: Seconds between idle timeout checks (default 60)
            start_lock_waiting: Told True before ``start`` waits on the start
                lock another start holds, and False once it has the lock
            serving: Called once ``start`` has bound and published the
                daemon, which ends the start
            runtime_paths_released: Called when shutdown begins, just before
                the socket and PID file are unlinked, so whatever else the
                daemon published about them (the socket discovery file) goes
                before a successor can write its own
            deferred_startup: ``(description, step)`` pairs of start-up work that
                does not change how a request is answered. ``start`` runs them
                in a worker thread once the socket is bound, so requests are
                served while they run. A step that fails is logged and the
                rest still run; the daemon keeps serving.
            untracked_dir: Where an RSS-ceiling recycle is recorded for
                ``status``; None records nothing
            rss_reader: Reads this process's RSS in MiB (None when unreadable);
                replaceable so a test need not grow real memory
            rss_check_interval: Seconds between RSS-ceiling checks
        """
        self.config = config
        self._untracked_dir = untracked_dir
        self._rss_reader = rss_reader
        self._rss_check_interval = rss_check_interval
        self.controller = controller
        self._start_lock_waiting = start_lock_waiting
        self._serving = serving
        self._runtime_paths_released = runtime_paths_released
        # (st_dev, st_ino) of the legacy socket this daemon bound; shutdown
        # removes the socket only while it still has this identity.
        self._bound_socket_identity: tuple[int, int] | None = None
        self._deferred_startup = deferred_startup
        self.server: asyncio.Server | None = None
        self._event_servers: dict[str, asyncio.Server] = {}
        # Wire event name -> why its per-event socket was not bound; reported
        # by the ``health`` action (Plan 00466 N24 review 2 P1).
        self._event_socket_skips: dict[str, str] = {}
        # Judged calls by arrival path, reported by the ``health`` action
        # (Plan 00652 Task 2.3) so a silent permanent fallback to the bash
        # forwarder cannot hide the lost relay-direct win.
        self._arrivals = ArrivalCounter()
        self.last_activity: float = time.time()
        self.shutdown_event = asyncio.Event()
        # Set once `start()` has finished both binding steps (legacy socket
        # + per-event listeners, best-effort) -- the deterministic readiness
        # signal a caller awaits instead of guessing a fixed sleep duration
        # (Plan 00466 N39 widened: 13 call sites in
        # test_event_socket_listeners.py raced a fixed 100 ms against these
        # same two awaited steps under host load).
        self.started_event = asyncio.Event()
        # Set once the deferred start-up work has finished, failed, or there
        # was none; a caller awaits it instead of guessing a duration.
        self.deferred_startup_done = asyncio.Event()
        self._active_requests = 0
        # Client connections open now, so a shutdown can abort the ones that
        # outlast its grace.
        self._open_writers: set[asyncio.StreamWriter] = set()
        self._shutdown_requested = False
        # A new daemon lifetime may own repairs again (a stop refuses new ones).
        # Imported here: the install package imports this module at load time.
        from claude_code_hooks_daemon.install.relay_repair import resume_owned_spawns

        resume_owned_spawns()
        self._shutdown_task: asyncio.Task[None] | None = None
        self._idle_check_interval = idle_check_interval
        self._is_new_controller = isinstance(controller, Controller)
        self._input_validators: dict[str, Any] = {}  # Cached validators per event type

        # Configure logging with memory handler and stderr for errors
        self._setup_logging(config.log_level)

    def _setup_logging(self, log_level: str) -> None:
        """Configure logging with memory handler and stderr error output.

        Checks HOOKS_DAEMON_LOG_LEVEL environment variable first, falls back to config.

        Args:
            log_level: Log level string from config (DEBUG, INFO, WARNING, ERROR, CRITICAL)
        """
        global _memory_log_handler

        # Check for environment variable override
        env_log_level = os.environ.get("HOOKS_DAEMON_LOG_LEVEL", "").strip().upper()
        valid_levels = ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]

        # Use env var if valid, otherwise use config
        if env_log_level and env_log_level in valid_levels:
            effective_log_level = env_log_level
            logger.debug(
                "Using log level %s from HOOKS_DAEMON_LOG_LEVEL env var (config: %s)",
                effective_log_level,
                log_level,
            )
        else:
            effective_log_level = log_level
            if env_log_level:
                logger.warning(
                    "Invalid HOOKS_DAEMON_LOG_LEVEL value '%s', using config value '%s'",
                    env_log_level,
                    log_level,
                )

        # Create memory handler
        _memory_log_handler = MemoryLogHandler(max_records=1000)
        _memory_log_handler.setLevel(logging.DEBUG)  # Capture all levels in memory

        # Create formatter
        formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
        _memory_log_handler.setFormatter(formatter)

        # Create stderr handler for ERROR and above only
        stderr_handler = logging.StreamHandler(sys.stderr)
        stderr_handler.setLevel(logging.ERROR)
        stderr_handler.setFormatter(formatter)

        # Configure root logger
        root_logger = logging.getLogger()
        root_logger.setLevel(getattr(logging, effective_log_level))

        # Remove any existing handlers
        root_logger.handlers.clear()

        # Add our handlers
        root_logger.addHandler(_memory_log_handler)
        root_logger.addHandler(stderr_handler)

    def _should_validate_input(self) -> bool:
        """Check if input validation is enabled.

        Environment variable HOOKS_DAEMON_INPUT_VALIDATION overrides config.

        Returns:
            True if validation should be performed
        """
        # Check environment variable first
        env_enabled = os.environ.get("HOOKS_DAEMON_INPUT_VALIDATION", "").strip().lower()
        if env_enabled in ("true", "1", "yes"):
            return True
        if env_enabled in ("false", "0", "no"):
            return False

        # Fall back to config
        return self.config.input_validation.enabled

    def _is_strict_validation(self) -> bool:
        """Check if strict validation mode is enabled.

        Environment variable HOOKS_DAEMON_VALIDATION_STRICT overrides config.

        Returns:
            True if strict mode (fail-closed) should be used
        """
        # Check environment variable first
        env_strict = os.environ.get("HOOKS_DAEMON_VALIDATION_STRICT", "").strip().lower()
        if env_strict in ("true", "1", "yes"):
            return True
        if env_strict in ("false", "0", "no"):
            return False

        # Either key is enough: the daemon-wide one, or the one for input alone.
        return self.config.strict_mode or self.config.input_validation.strict_mode

    def _get_input_validator(self, event_type: str) -> Any:
        """Get or create cached validator for event type.

        Args:
            event_type: Event name (PreToolUse, PostToolUse, etc.)

        Returns:
            Draft7Validator instance or None if schema not found

        Raises:
            RuntimeError: If jsonschema import fails in strict_mode
        """
        if event_type not in self._input_validators:
            schema = get_input_schema(event_type)
            if schema:
                try:
                    from jsonschema import Draft7Validator

                    self._input_validators[event_type] = Draft7Validator(schema)
                except ImportError as e:
                    # TIER 2: Crash in strict_mode, log warning in non-strict
                    if self._is_strict_validation():
                        raise RuntimeError(
                            "Input validation is required in strict_mode but jsonschema is not installed. "
                            "Install with: pip install jsonschema"
                        ) from e
                    log_and_continue(
                        logger,
                        e,
                        reason=(
                            "jsonschema is not installed, so input validation is disabled "
                            "outside strict mode; hook inputs are then handled unvalidated "
                            "rather than refusing every hook"
                        ),
                    )
                    return None
        return self._input_validators.get(event_type)

    def _validate_hook_input(self, event_type: str, hook_input: dict[str, Any]) -> list[str]:
        """Validate hook_input against event-specific schema.

        Args:
            event_type: Event name (PreToolUse, PostToolUse, etc.)
            hook_input: Hook input dictionary

        Returns:
            List of validation error messages (empty if valid)
        """
        validator = self._get_input_validator(event_type)
        if validator is None:
            return []  # Unknown event type or jsonschema not available

        errors = []
        for error in validator.iter_errors(hook_input):
            path = ".".join(str(p) for p in error.path) if error.path else "root"
            errors.append(f"{path}: {error.message}")

        return errors

    def _validation_error_response(
        self, event_type: str, validation_errors: list[str], request_id: str | None
    ) -> dict[str, Any]:
        """Create error response for validation failure.

        Args:
            event_type: Event type that failed validation
            validation_errors: List of validation error messages
            request_id: Optional request ID

        Returns:
            Error response dictionary
        """
        response: dict[str, Any] = {
            "error": "input_validation_failed",
            "details": validation_errors,
            "event_type": event_type,
        }
        if request_id:
            response["request_id"] = request_id
        return response

    async def start(self) -> None:
        """Start the daemon server.

        - Writes PID file
        - Creates Unix socket server
        - Starts idle timeout monitor
        - Handles graceful shutdown signals
        """
        socket_path = self.config.socket_path_obj
        logger.info("Starting hooks daemon on %s", socket_path)

        self._ensure_scratch_dir_best_effort()
        self._write_protected_paths_snapshot_best_effort()

        # Acquire the socket atomically across the probe->unlink->bind critical
        # section (Plan 00127, Finding 3). Without serialisation two fresh
        # same-root starts can both observe the socket as not-live and race to
        # unlink a freshly-bound peer. An exclusive flock on a sibling lock file
        # serialises them: the loser re-runs the probe inside the lock, finds
        # the winner LIVE, and reuses (raises DaemonAlreadyRunningError).
        await self._acquire_socket_and_bind(socket_path)

        # Set socket permissions (owner read/write, group read, world none)
        if socket_path:
            socket_path.chmod(0o660)

        logger.info("Daemon listening on %s", socket_path)

        # Plan 00290: per-event listeners, bound only when the transport
        # config needs them (§1.3). Only reached once this process has WON
        # the legacy-socket reuse gate above — a start that loses the race
        # (DaemonAlreadyRunningError) never touches the events dir.
        await self._bind_event_sockets(socket_path)

        # Both binding steps above are complete (best-effort for the
        # per-event listeners -- a partial bind still reaches here). A
        # caller waiting on `started_event` can now safely assume the
        # legacy socket is live and `_event_servers` holds its final set.
        self.started_event.set()
        if self._serving is not None:
            self._serving()

        # The socket is live, so what is left of start-up runs behind it
        # (Plan 00495 Task 2.5); a request arriving now is answered at once.
        deferred_startup_task = asyncio.create_task(self._run_deferred_startup())

        # Setup signal handlers for graceful shutdown
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, partial(self._signal_handler, sig))

        # Start idle timeout monitor
        idle_monitor_task = asyncio.create_task(self._monitor_idle_timeout())

        # Start periodic file touch (keeps runtime files fresh so stale cleanup
        # can distinguish live containers from dead ones by mtime)
        touch_task = asyncio.create_task(self._touch_daemon_files_periodically())

        # Start the straggler-health watchdog (Plan 00466 N40 M2): self-
        # restarts once an abandoned handler dispatch has run too long.
        straggler_monitor_task = asyncio.create_task(self._monitor_straggler_health())

        # Recycle past the RSS ceiling (Plan 00648 Task 3.1): the ordinary
        # shutdown, so in-flight requests finish; the next hook call
        # lazy-starts a fresh daemon.
        rss_task = asyncio.create_task(
            watch_rss_ceiling(
                self.config.memory.rss_ceiling_mib,
                self._rss_reader,
                self._rss_check_interval,
                self._recycle_for_memory,
                self._untracked_dir,
                _utc_timestamp,
            )
        )

        # Wait for shutdown event
        await self.shutdown_event.wait()

        # Cancel background tasks
        rss_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await rss_task
        idle_monitor_task.cancel()
        touch_task.cancel()
        straggler_monitor_task.cancel()
        deferred_startup_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await idle_monitor_task
        with contextlib.suppress(asyncio.CancelledError):
            await touch_task
        with contextlib.suppress(asyncio.CancelledError):
            await straggler_monitor_task
        with contextlib.suppress(asyncio.CancelledError):
            await deferred_startup_task

        logger.info("Daemon shutdown complete")

    async def _recycle_for_memory(self, record: RecycleRecord) -> None:
        """Shut down because the RSS passed its ceiling (already logged and recorded)."""
        await self.shutdown()

    async def _run_deferred_startup(self) -> None:
        """Run the deferred start-up steps in a worker thread, then say they are done."""
        try:
            await asyncio.get_running_loop().run_in_executor(None, self._run_deferred_steps)
        finally:
            self.deferred_startup_done.set()

    def _run_deferred_steps(self) -> None:
        """Run each deferred step, logging one that fails and carrying on with the rest."""
        for description, step in self._deferred_startup:
            if self._shutdown_requested:
                # A step started now could spawn work the stop has already ended.
                logger.info("Skipping deferred start-up step '%s': shutting down", description)
                continue
            try:
                step()
            except Exception as exc:
                log_and_continue(
                    logger,
                    exc,
                    reason=f"the deferred start-up step '{description}' only maintains files and warms caches; its failure must not stop the daemon serving hooks, and the next restart retries it",
                    level=logging.ERROR,
                )

    @staticmethod
    def _ensure_scratch_dir_best_effort() -> None:
        """Make the sanctioned scratch directory exist before anything needs it.

        Plan 00333. ``project_containment`` denies a write outside the
        repository root and points the agent at ``untracked/scratch/``; if that
        directory does not exist, the guard blocks a real need and names a path
        that is not there.

        Fail-open, on the same sanctioned contract as
        ``_capture_payload_best_effort``: an unwritable project root (OSError)
        or an uninitialised ProjectContext (RuntimeError) is logged at warning
        level — never silently swallowed — and startup continues. Refusing to
        start the daemon over a missing scratch directory would trade a small
        inconvenience for the loss of every safety-critical handler.
        """
        try:
            ensure_scratch_dir(ProjectContext.project_root())
        except (OSError, RuntimeError) as exc:
            log_and_continue(
                logger,
                exc,
                reason="a scratch directory that cannot be ensured only costs the agents a ready-made scratch location; the daemon must still serve hooks",
            )

    @staticmethod
    def _write_protected_paths_snapshot_best_effort() -> None:
        """Write the protected-path globs init.sh reads while the daemon is down.

        Plan 00555 Task 2.5. Written at start only: config is read at restart,
        so the snapshot cannot go stale between restarts. Fail-open on an
        unwritable directory: init.sh then falls back to its built-in default
        globs, which still protect, and the daemon must still serve hooks.
        """
        try:
            sfm.write_protected_paths_snapshot()
        except (OSError, RuntimeError) as exc:
            log_and_continue(
                logger,
                exc,
                reason="a snapshot that cannot be written leaves init.sh on its built-in default globs, which still protect; the daemon must still serve hooks",
            )

    @staticmethod
    def _start_lock_path(socket_path: Path) -> Path:
        """Sibling lock-file path used to serialise concurrent same-root starts."""
        return start_lock_path(socket_path)

    async def _acquire_socket_and_bind(self, socket_path: Path | None) -> None:
        """Atomically reuse-or-acquire ``socket_path`` and bind the server.

        Plan 00127 (Findings 1 + 3). Holds an exclusive ``flock`` over a sibling
        lock file across the entire probe -> PID-write -> unlink -> bind
        critical section so near-simultaneous same-root starts serialise: the
        winner binds, the loser re-probes inside the lock, finds the winner LIVE
        and reuses (raises :class:`DaemonAlreadyRunningError`).

        Invariants:
          - A LIVE socket is NEVER unlinked (Decision 1).
          - A socket is unlinked ONLY on a DEFINITIVE ``NOT_LIVE`` probe
            (ConnectionRefused / absent = provably nobody listening, safe to
            unlink regardless of PID state).
          - An ``INDETERMINATE`` probe (timeout against a busy-but-live daemon,
            or a transient OSError such as fd exhaustion in THIS process) is
            treated as LIVE and never unlinked: with a live PID it is a
            healthy-but-busy incumbent (reuse); even with no live PID the socket
            cannot be proven dead, so it is still not unlinked (reuse/fail-safe).
        """
        if socket_path is None:
            # No socket configured — nothing to gate. Bind directly.
            await self._bind_unix_server(socket_path)
            return

        # Open (create) the lock file; the fd is held for the whole critical
        # section. flock is advisory but every daemon start takes the same lock,
        # so they serialise against each other.
        # NOTE: on a filesystem where flock is a no-op (older NFS without lockd,
        # some 9p configs) mutual exclusion is lost, but correctness still
        # degrades SAFELY — two racing winners both reach start_unix_server and
        # the loser fails loudly (OSError -> exit 1) rather than silently
        # orphaning a daemon. The supported shared-untracked deployment is a
        # normal-disk bind mount (ext4) where flock works across PID namespaces.
        lock_fd = _open_start_lock(socket_path)
        try:
            # flock(LOCK_EX) is a BLOCKING syscall. Acquire it in a thread so a
            # competing in-process start (and, more importantly, the event loop
            # itself) is never blocked while another holder finishes its
            # critical section. In production each daemon is its own process, but
            # offloading keeps the loop responsive and avoids a single-loop
            # deadlock where the waiter starves the holder.
            loop = asyncio.get_running_loop()
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                # Another start holds it. The wait spends no CPU and finishes
                # no step, so it is announced, or the parent reads it as a
                # stall (review 8, R8-2).
                self._report_start_lock_wait(True)
                await loop.run_in_executor(None, fcntl.flock, lock_fd, fcntl.LOCK_EX)
                self._report_start_lock_wait(False)
            await self._reuse_or_clear_socket(socket_path)

            # Write PID file only once we hold the lock and have cleared any
            # stale socket — guarantees the PID we publish matches the daemon
            # that is about to own the socket.
            if self.config.pid_file_path_obj:
                await self._write_pid_file()

            await self._bind_unix_server(socket_path)
        finally:
            # Releasing the flock and closing the fd AFTER bind makes the
            # publish atomic: a competing start cannot observe the half-bound
            # state. The on-disk lock file is intentionally left in place
            # (cheap, reused by the next start).
            with contextlib.suppress(OSError):
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
            os.close(lock_fd)

    def _report_start_lock_wait(self, waiting: bool) -> None:
        """Tell whoever launched this start whether it is waiting on the lock."""
        if self._start_lock_waiting is not None:
            self._start_lock_waiting(waiting)

    async def _reuse_or_clear_socket(self, socket_path: Path) -> None:
        """Probe ``socket_path`` and either reuse a live incumbent or clear a stale one.

        Must be called while holding the start lock. Raises
        :class:`DaemonAlreadyRunningError` on any non-NOT_LIVE outcome (LIVE, or
        INDETERMINATE with or without a live PID — never steal a possibly-live
        socket); unlinks ONLY on a definitive ``NOT_LIVE`` probe.
        """
        if not socket_path.exists():
            return  # Nothing on disk — fresh bind.

        liveness = await _probe_socket_liveness(socket_path)
        if liveness is _SocketLiveness.LIVE:
            logger.info(_LOG_LIVE_SOCKET_REUSE, socket_path)
            raise DaemonAlreadyRunningError(_ERR_DAEMON_ALREADY_RUNNING.format(socket=socket_path))

        if liveness is _SocketLiveness.INDETERMINATE:
            # Not a definitive not-listening signal. If the PID file still names
            # a live process, treat the incumbent as a healthy-but-busy daemon
            # and reuse rather than risk unlinking a live socket (Finding 1).
            if _pid_file_points_at_live_process(self.config.pid_file_path_obj):
                logger.info(_LOG_PROBE_INDETERMINATE, socket_path, "live PID present")
                raise DaemonAlreadyRunningError(
                    _ERR_DAEMON_ALREADY_RUNNING.format(socket=socket_path)
                )
            # Indeterminate probe AND no live PID: the socket cannot be proven
            # stale. Fail safe — do NOT unlink. A genuinely dead daemon leaves a
            # ConnectionRefused (NOT_LIVE) socket, not an indeterminate one.
            logger.info(_LOG_PROBE_INDETERMINATE, socket_path, "no live PID")
            raise DaemonAlreadyRunningError(_ERR_DAEMON_ALREADY_RUNNING.format(socket=socket_path))

        # Definitive NOT_LIVE: a ConnectionRefused/absent socket is provably
        # dead (nobody is listening) regardless of PID state, so unlinking is
        # safe and lets a fresh start replace it. A wedged daemon with a live
        # PID but a refused socket is also correctly replaced here — its socket
        # is dead either way.
        logger.warning(_LOG_UNLINK_STALE_SOCKET, socket_path)
        socket_path.unlink()

    async def _bind_unix_server(self, socket_path: Path | None) -> None:
        """Bind the asyncio Unix-socket server at ``socket_path``."""
        # Override asyncio's 64KiB readline buffer default — a single PostToolUse
        # Edit on a large file (e.g. cli.py at 102KB) sends a JSON request larger
        # than that and readline() raises LimitOverrunError, which the caller
        # turns into a silent {"error":"Separator is found..."} response. See
        # SocketLimit docstring for full context (Plan 00101 Phase 10).
        try:
            self.server = await asyncio.start_unix_server(
                self._handle_client,
                path=str(socket_path),
                limit=SocketLimit.REQUEST_BUFFER_BYTES,
            )
        except OSError as e:
            # AF_UNIX socket path too long or other socket creation failure
            logger.error(
                "Failed to create Unix socket at %s (length=%d): %s",
                socket_path,
                len(str(socket_path)),
                e,
            )
            raise
        self._record_bound_socket_identity(socket_path)

    def _record_bound_socket_identity(self, socket_path: Path | None) -> None:
        """Remember which filesystem entry this daemon's bind created."""
        if socket_path is None:
            return
        try:
            stat = socket_path.lstat()
        except OSError as e:
            # A socket just bound that cannot be inspected is a failed start:
            # without its identity shutdown could never tell it from a successor's.
            logger.error("Cannot read the identity of the bound socket %s: %s", socket_path, e)
            raise
        self._bound_socket_identity = (stat.st_dev, stat.st_ino)

    async def _bind_event_sockets(self, legacy_socket_path: Path | None) -> None:
        """Bind one per-event Unix listener alongside the legacy socket (Plan 00290).

        Gated on ``config.transport.relay_enabled or config.transport.nc_enabled``
        (DESIGN-socket-relay.md §1.3); with both False (the default) this is a
        no-op and today's runtime is byte-identical. A pre-existing
        ``events{suffix}/`` dir is removed wholesale first — per-event sockets
        carry no reuse semantics (§1.2) — then one listener is bound per
        ``wired_event_metas()`` entry. Binding is BEST-EFFORT per socket: a
        failure logs ERROR and that event is still served via the legacy
        socket (§1.2).
        """
        transport = self.config.transport
        if not (transport.relay_enabled or transport.nc_enabled):
            return
        if legacy_socket_path is None:
            return

        from claude_code_hooks_daemon.daemon.paths import (
            get_event_socket_dir_from_untracked,
            get_event_socket_path_in_dir,
            publish_events_dir_location,
        )

        events_dir = get_event_socket_dir_from_untracked(legacy_socket_path.parent)
        # Plan 00295 Task 2.6: a predictable path (the AF_UNIX-overflow
        # fallback root can be a shared /tmp) that is ALREADY a symlink when
        # we get here could have been pre-planted by another user to
        # redirect where per-event sockets get bound. Refuse the whole rung
        # rather than mkdir/bind through it -- checked BEFORE any rmtree or
        # mkdir call touches the path at all.
        if events_dir.is_symlink():
            logger.error(
                "Refusing to bind per-event sockets: %s is a pre-existing symlink "
                "(possible symlink attack on a predictable path) — served only via "
                "the legacy socket",
                events_dir,
            )
            self._event_socket_skips = {
                meta.wire_key.value: f"events dir {events_dir} is a pre-existing symlink"
                for meta in wired_event_metas()
            }
            return
        if events_dir.exists():
            try:
                shutil.rmtree(events_dir)
            except OSError as e:
                # Not fatal to the rung: the per-socket bind loop below
                # already reports (and gracefully skips) an individual
                # OSError, so a stale directory that fails to clear does not
                # need a separate abort path — it just risks the same
                # per-socket "address already in use" a stale leftover
                # socket file would raise, which that loop already handles.
                log_and_continue(
                    logger,
                    e,
                    reason=f"a stale events dir {events_dir} that will not clear only risks per-socket address-in-use errors, which the bind loop below reports and skips one by one",
                    level=logging.ERROR,
                )
        events_dir.mkdir(parents=True, mode=0o750, exist_ok=True)
        try:
            publish_events_dir_location(legacy_socket_path.parent, events_dir)
        except OSError as e:
            log_and_continue(
                logger,
                e,
                reason=(
                    "without the events-dir location file a forwarder cannot find a fallback "
                    "events dir and uses the legacy socket; the daemon itself is unaffected"
                ),
                level=logging.ERROR,
            )

        bound: dict[str, asyncio.Server] = {}
        skipped: dict[str, str] = {}
        for meta in wired_event_metas():
            event_socket_path = get_event_socket_path_in_dir(events_dir, meta.bash_key)
            if event_socket_path is None:
                logger.warning(
                    "Skipping per-event socket for %s: path exceeds the AF_UNIX "
                    "length limit even under the events dir; served only via "
                    "the legacy socket",
                    meta.json_key,
                )
                skipped[meta.wire_key.value] = (
                    f"{events_dir / meta.bash_key}.sock exceeds the AF_UNIX path length limit"
                )
                continue
            try:
                # wire_key, NOT json_key: the request envelope's event field
                # must carry the typed wire value (json_key diverges for
                # status-line, and HookEvent validation rejects it).
                event_server = await asyncio.start_unix_server(
                    partial(self._handle_event_client, meta.wire_key.value),
                    path=str(event_socket_path),
                    limit=SocketLimit.REQUEST_BUFFER_BYTES,
                )
            except OSError as e:
                logger.error(
                    "Failed to bind per-event socket %s (%s): %s",
                    event_socket_path,
                    meta.wire_key.value,
                    e,
                )
                skipped[meta.wire_key.value] = f"bind failed: {e}"
                continue
            # Securing the socket is the second half of binding it, so it
            # shares the first half's best-effort contract: one event drops to
            # the legacy socket, the other thirty keep theirs. An unguarded
            # chmod here would throw out of this loop and out of start(),
            # costing ALL the per-event sockets over one file — and the window
            # is real rather than theoretical, because this method rmtree's the
            # events dir at entry, so a second daemon starting concurrently for
            # the same project can delete the socket in between.
            #
            # Skipped rather than served: without the chmod the socket carries
            # umask-derived permissions instead of 0o660.
            try:
                event_socket_path.chmod(0o660)
            except OSError as e:
                logger.error(
                    "Failed to secure per-event socket %s (%s): %s — skipping it",
                    event_socket_path,
                    meta.wire_key.value,
                    e,
                )
                await _discard_unsecured_socket(event_server, event_socket_path)
                skipped[meta.wire_key.value] = f"could not be secured: {e}"
                continue
            bound[meta.wire_key.value] = event_server

        self._event_servers = bound
        self._event_socket_skips = skipped
        total_wired = len(wired_event_metas())
        if len(bound) < total_wired:
            # Plan 00290 F3 fix (canary run 2): the canary saw most events
            # silently unbound with no summary signal — only the per-socket
            # WARNING/ERROR lines above, easy to miss in a long log. A
            # shortfall is now ALSO surfaced as one line naming the count, so
            # `bin/hooks-daemon logs`/status reporting can flag it without
            # grepping for every individual skip.
            logger.warning(
                "Only %d/%d per-event socket(s) bound under %s — the rest are "
                "served only via the legacy socket (see per-socket warnings above)",
                len(bound),
                total_wired,
                events_dir,
            )
        elif bound:
            logger.info("Bound %d per-event socket(s) under %s", len(bound), events_dir)

    @staticmethod
    async def _read_event_payload(reader: asyncio.StreamReader, limit: int) -> bytes:
        """Read a per-event connection to EOF, bounded by ``limit`` bytes.

        ``asyncio.StreamReader.read(-1)`` (read-to-EOF) does not honour the
        stream's ``limit`` the way ``readline``/``readuntil`` do, so an
        unbounded per-event payload would bypass the same cap the legacy
        socket enforces via ``SocketLimit.REQUEST_BUFFER_BYTES``. Reading in
        chunks and checking the running total closes that gap.

        Raises:
            ValueError: If the payload exceeds ``limit`` bytes.
        """
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = await reader.read(_EVENT_PAYLOAD_READ_CHUNK_BYTES)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise ValueError(f"event socket payload exceeds {limit} bytes")
            chunks.append(chunk)
        return b"".join(chunks)

    @staticmethod
    async def _drain_oversized_request(reader: _ChunkReader) -> None:
        """Discard the rest of an over-limit legacy-socket request.

        Plan 00466 N40 m5. Called after ``readline()`` raises on exceeding
        ``SocketLimit.REQUEST_BUFFER_BYTES``: the sender's write may still be
        landing, and responding + closing while data is still unread can make
        a Unix domain socket RST rather than cleanly FIN-close, losing the
        error response the caller is about to send.

        This protocol carries no length header, so there is no way to know
        "every byte the sender meant to send has now been read" versus "the
        sender has gone quiet but is not done" -- the real client
        (``init.sh``) sends its whole request with one blocking call before
        it ever tries to read a response, so by the time we get here it has
        nothing left to send, and ``reader.read()`` would otherwise block
        forever waiting for bytes that are never coming (the peer is idle,
        not at EOF). Each read is therefore individually bounded by
        ``_OVERSIZED_REQUEST_DRAIN_PER_READ_TIMEOUT_SECONDS``: silence for
        that long reads as "nothing more is coming", not as "still arriving".
        The running total is additionally capped by
        ``_OVERSIZED_REQUEST_DRAIN_CAP_BYTES`` so a sender that keeps
        streaming cannot hang this connection indefinitely either, and the
        elapsed time by ``_OVERSIZED_REQUEST_DRAIN_TOTAL_SECONDS`` so neither
        can one that trickles.
        """
        deadline = _drain_clock() + _OVERSIZED_REQUEST_DRAIN_TOTAL_SECONDS
        drained = 0
        while drained < _OVERSIZED_REQUEST_DRAIN_CAP_BYTES:
            remaining = deadline - _drain_clock()
            if remaining <= 0:
                return
            try:
                chunk = await asyncio.wait_for(
                    reader.read(_EVENT_PAYLOAD_READ_CHUNK_BYTES),
                    timeout=min(_OVERSIZED_REQUEST_DRAIN_PER_READ_TIMEOUT_SECONDS, remaining),
                )
            except (TimeoutError, ConnectionResetError, BrokenPipeError, OSError) as e:
                log_and_continue(
                    logger,
                    e,
                    reason="the oversized request is already rejected; a peer that is gone or too slow only cuts short the discard of its remaining bytes",
                )
                break
            if not chunk:
                return
            drained += len(chunk)

    async def _answer_event(
        self,
        event_json_key: str,
        hook_input: Any,
        writer: asyncio.StreamWriter,
        *,
        arrival_time: float | None = None,
    ) -> None:
        """Dispatch one parsed event-socket payload and write its response.

        Args:
            arrival_time: ``time.perf_counter()`` reading taken at request
                arrival (Plan 00466 N40 M1), forwarded to
                ``_process_request`` so the chain deadline is measured from
                before this coroutine was even scheduled, not from wherever
                it happens to start executing.
        """
        if isinstance(hook_input, dict) and not hook_input.get(HookInputField.HOOK_EVENT_NAME):
            hook_input[HookInputField.HOOK_EVENT_NAME] = event_json_key

        # Raw-text mode (issue #131) exists for the Status socket only; the flag
        # is consumed here so no handler or schema ever sees it.
        raw_text = False
        if isinstance(hook_input, dict) and event_json_key == _STATUS_WIRE_KEY:
            raw_text = hook_input.pop(HookInputField.RAW_TEXT, False) is True

        response = await self._process_request(
            {"event": event_json_key, "hook_input": hook_input}, arrival_time=arrival_time
        )
        if event_json_key == _PRE_TOOL_USE_WIRE_KEY and not _pre_tool_use_response_looks_valid(
            response
        ):
            # Plan 00466 N24 review 3 MA2: _process_request answered, but not
            # with a judged PreToolUse verdict (an invalid_request or
            # input_validation_failed error envelope, for example). A
            # byte-pump relay client cannot apply this check itself, so
            # refuse to put a non-verdict shape on this wire at all.
            logger.warning(
                "Non-verdict response on PreToolUse event socket: %s",
                json.dumps(response)[:200],
            )
            response = _pre_tool_use_transport_deny_response()
        response_json = json.dumps(response)

        if is_blocking_response(response):
            log_blocking_response(response_json, debug_enabled=logger.isEnabledFor(logging.DEBUG))

        writer.write(_raw_text_reply(response) if raw_text else response_json.encode())
        await writer.drain()

    async def _handle_event_client(
        self, event_json_key: str, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        """Handle a connection on a per-event socket (Plan 00290, EOF framing).

        Reads the raw hook payload to EOF, synthesises the legacy envelope
        ``{"event": event_json_key, "hook_input": <parsed>}`` and dispatches
        through the SAME ``_process_request`` path the legacy socket uses
        (DESIGN-socket-relay.md §2). A malformed or oversized payload fails
        open with an empty ``{}`` response for every event EXCEPT PreToolUse
        — Claude Code must always receive valid JSON, and ``{}`` carries no
        policy (the same passthrough contract every unhandled event already
        gets). On the PreToolUse socket specifically, a malformed/oversized
        payload, an uncaught exception, and (Plan 00466 N24 review 3 MA2) any
        judged-but-non-verdict response all fail CLOSED instead, via
        ``_pre_tool_use_transport_deny_response()``.

        **hook_event_name enrichment (Plan 00290 dogfood field report, commit
        9d353fd3 EMERGENCY suspension, defect 2)**: the legacy bash transport
        injects ``hook_input['hook_event_name'] = event_name`` itself before
        dispatch (``.claude/init.sh``'s ``send_request_stdin`` — the
        Status-line special case, since Claude Code's real status-line
        payload never carries it). A byte-pump relay client can never
        perform that injection (it never parses JSON), so it is mirrored
        here instead — the daemon already knows the wire event name from
        which per-event socket the connection arrived on, so this is a pure
        server-side backstop with no policy: an ALREADY-present
        ``hook_event_name`` (the common case — Claude Code sends it natively
        for most events) is never overwritten.
        """
        self._active_requests += 1
        self._open_writers.add(writer)
        self.last_activity = time.time()
        # Plan 00466 N40 M1: the chain deadline is measured from HERE, not
        # from wherever `_process_request` eventually gets scheduled --
        # `run_in_executor` queueing below must count against the budget
        # too, or a request already judged late by the client's own socket
        # timeout still looks on-time to the chain.
        arrival_time = time.perf_counter()
        try:
            try:
                raw = await self._read_event_payload(reader, SocketLimit.REQUEST_BUFFER_BYTES)
                hook_input = json.loads(raw.decode())
            except (ValueError, json.JSONDecodeError, UnicodeDecodeError) as exc:
                logger.warning(
                    "Malformed or oversized payload on event socket %s: %s",
                    event_json_key,
                    exc,
                )
                fail_response = (
                    _pre_tool_use_transport_deny_response()
                    if event_json_key == _PRE_TOOL_USE_WIRE_KEY
                    else {}
                )
                writer.write(json.dumps(fail_response).encode())
                await writer.drain()
            else:
                peer = _peer_pid(writer)  # one SO_PEERCRED query for both stamps
                peer_environ = _read_peer_environ(peer)  # one environ read for both
                self._arrivals.record(classify_event_socket_peer(peer_environ))
                _stamp_session_hostname(hook_input, writer, peer, peer_environ)
                _stamp_teamchat_signals(hook_input, peer, peer_environ)
                _stamp_session_path(hook_input, peer_environ)
                _stamp_peer_pid(hook_input, writer, peer)
                await self._answer_event(
                    event_json_key, hook_input, writer, arrival_time=arrival_time
                )

        except (BrokenPipeError, ConnectionResetError):
            self._log_lost_peer(None)
        except Exception as e:
            logger.exception("Error handling event-socket client (%s): %s", event_json_key, e)
            fail_response = (
                _pre_tool_use_transport_deny_response()
                if event_json_key == _PRE_TOOL_USE_WIRE_KEY
                else {}
            )
            with contextlib.suppress(OSError):
                writer.write(json.dumps(fail_response).encode())
                await writer.drain()
        finally:
            self._active_requests -= 1
            self._open_writers.discard(writer)
            await self._close_writer(writer)

    def _signal_handler(self, sig: signal.Signals) -> None:
        """Handle shutdown signals.

        Args:
            sig: Signal received (SIGTERM or SIGINT)
        """
        logger.info("Received signal %s, initiating graceful shutdown", sig.name)
        # Store task reference to prevent GC, task runs independently
        self._shutdown_task = asyncio.create_task(self.shutdown())

    # Touch daemon files every 1 hour so stale-file cleanup can tell live from dead
    _TOUCH_INTERVAL_SECONDS = 3600

    async def _touch_daemon_files_periodically(self) -> None:
        """Periodically touch this daemon's runtime files to mark them as active.

        Active containers must call this regularly so that startup cleanup can
        identify dead containers by file age and remove their orphaned files.
        """
        try:
            while not self._shutdown_requested:
                await asyncio.sleep(self._TOUCH_INTERVAL_SECONDS)
                socket_path = self.config.socket_path_obj
                if socket_path and socket_path.parent.is_dir():
                    from claude_code_hooks_daemon.daemon.paths import touch_daemon_files_in_dir

                    touch_daemon_files_in_dir(socket_path.parent)
                    logger.debug("Touched daemon runtime files")
        except asyncio.CancelledError:
            logger.debug("Daemon file touch task cancelled")
            raise

    async def _monitor_idle_timeout(self) -> None:
        """Monitor idle timeout and shutdown if exceeded.

        Checks periodically (based on idle_check_interval) if idle timeout has been exceeded.
        Shuts down gracefully when no recent activity.
        """
        try:
            while not self._shutdown_requested:
                await asyncio.sleep(self._idle_check_interval)

                idle_time = time.time() - self.last_activity
                if idle_time >= self.config.idle_timeout_seconds:
                    logger.info(
                        "Idle timeout exceeded (%.1fs >= %ds), shutting down",
                        idle_time,
                        self.config.idle_timeout_seconds,
                    )
                    await self.shutdown()
                    break
        except asyncio.CancelledError:
            logger.debug("Idle timeout monitor cancelled")
            raise

    # How often the straggler watchdog polls health (Plan 00466 N40 M2).
    # Cheap (one dict read from the shared dispatcher's own lock-protected
    # state) -- no need for this to track `_idle_check_interval`.
    _STRAGGLER_CHECK_INTERVAL_SECONDS = 10.0

    async def _monitor_straggler_health(self) -> None:
        """Self-restart once the oldest abandoned handler dispatch
        ("straggler") has been running longer than
        ``daemon.chain.straggler_restart_after_seconds`` (Plan 00466 N40
        M2).

        Enough stragglers pile up (each still consuming a thread, and for a
        CPU-bound one, real CPU) that the shared dispatcher's straggler cap
        (:mod:`core.bounded_dispatch`) denies every future PreToolUse call
        outright -- and the command an agent would use to recover
        (``bin/hooks-daemon restart``) is ITSELF a PreToolUse call, so
        nothing short of a restart gets through. Exiting here is recovery,
        not an outage: the client's own lazy auto-start (``ensure_daemon``
        in ``init.sh``) brings up a fresh process on the very next hook
        call, and that fresh process starts with zero stragglers.

        A crash reading health (e.g. a legacy controller with no
        ``get_health``, or one that raises) is logged and the loop keeps
        ticking -- a watchdog that dies silently on its own defect is worse
        than one that occasionally skips a cycle.
        """
        try:
            while not self._shutdown_requested:
                await asyncio.sleep(self._STRAGGLER_CHECK_INTERVAL_SECONDS)

                if not (self._is_new_controller and isinstance(self.controller, Controller)):
                    continue  # legacy controller: no get_health() to poll

                try:
                    health = self.controller.get_health()
                except Exception as exc:
                    log_and_continue(
                        logger,
                        exc,
                        reason="a failing straggler health check skips this cycle; the next cycle repeats it, so only one check is lost and a persistent failure keeps logging at ERROR",
                        level=logging.ERROR,
                    )
                    continue

                stragglers = health.get("stragglers")
                if not isinstance(stragglers, dict):
                    continue

                restart_after = stragglers.get("restart_after_seconds")
                if restart_after is None:
                    continue  # self-restart disabled
                oldest_age = stragglers.get("oldest_age_seconds", 0.0)
                # At the cap every event holding a SAFETY+BLOCKING handler is
                # refused, Stop included (which loops the agent), and nothing
                # can be judged until a restart: waiting for age only prolongs
                # it (Plan 00466 N40 review 2 mA3).
                at_capacity = stragglers.get("at_capacity") is True
                if at_capacity or oldest_age >= restart_after:
                    logger.critical(
                        "Self-restarting: %s (oldest abandoned handler dispatch has "
                        "run %.1fs; restart threshold %.1fs; %s straggler(s) total). "
                        "The client's own lazy auto-start will bring up a fresh "
                        "daemon on the next hook call.",
                        "the straggler cap is reached" if at_capacity else "a straggler is too old",
                        oldest_age,
                        restart_after,
                        stragglers.get("count", "?"),
                    )
                    await self.shutdown()
                    break
        except asyncio.CancelledError:
            logger.debug("Straggler health monitor cancelled")
            raise

    def _release_runtime_paths(self) -> None:
        """Remove the per-event socket dir, the socket and the PID file, in one step.

        Synchronous (no await), so another process sees them all go together.
        Removal failures other than an already-missing path are logged, never
        raised: shutdown must finish.

        Marks this daemon draining FIRST: from here its listener is bound to an
        unlinked path, and a successor's enforcement must not take it for a
        serving peer to stop while calls are still in flight.
        """
        pid_file_path = self.config.pid_file_path_obj
        if pid_file_path is not None:
            mark_draining(pid_file_path, os.getpid())
        if self._runtime_paths_released is not None:
            self._runtime_paths_released()

        socket_path = self.config.socket_path_obj
        # The PID file is the ownership record: a successor on the same paths
        # has overwritten it with its own pid. Unconfirmed means leave it.
        owns_pid_file = pid_file_path is not None and self._pid_file_is_ours(pid_file_path)
        if socket_path is not None and owns_pid_file:
            from claude_code_hooks_daemon.daemon.paths import get_event_socket_dir_from_untracked

            events_dir = get_event_socket_dir_from_untracked(socket_path.parent)
            if events_dir.exists():
                try:
                    shutil.rmtree(events_dir)
                    logger.debug("Removed per-event socket dir: %s", events_dir)
                except OSError as e:
                    log_and_continue(
                        logger,
                        e,
                        reason=f"an events dir {events_dir} left behind at shutdown is cleared by the next start's stale-dir removal, and shutdown must finish",
                        level=logging.ERROR,
                    )

        if socket_path is not None and self._socket_is_ours(socket_path):
            self._unlink_tolerantly(socket_path, "socket")

        if pid_file_path is not None and owns_pid_file:
            self._unlink_tolerantly(pid_file_path, "PID file")

    @staticmethod
    def _pid_file_is_ours(pid_file_path: Path) -> bool:
        """True only when the PID file names this process; unreadable or corrupt is not ours."""
        try:
            return parse_pid_text(pid_file_path.read_text(encoding="utf-8")) == os.getpid()
        except (OSError, UnicodeDecodeError):
            return False

    def _socket_is_ours(self, socket_path: Path) -> bool:
        """True only when the socket is the entry this daemon bound (device and inode)."""
        if self._bound_socket_identity is None:
            return False
        try:
            stat = socket_path.lstat()
        except OSError:
            return False
        return (stat.st_dev, stat.st_ino) == self._bound_socket_identity

    @staticmethod
    def _unlink_tolerantly(path: Path, what: str) -> None:
        """Remove ``path``; a path already gone or one that cannot be removed never aborts shutdown."""
        try:
            path.unlink(missing_ok=True)
            logger.debug("Removed %s: %s", what, path)
        except OSError as e:
            log_and_continue(
                logger,
                e,
                reason=f"a {what} {path} that cannot be removed is replaced by the next daemon start, and shutdown must finish",
                level=logging.ERROR,
            )

    async def shutdown(self) -> None:
        """Gracefully shutdown the daemon.

        - Sets shutdown flag
        - Removes the socket and PID files, so a new hook call lazy-starts a
          successor instead of finding this daemon
        - Waits for active requests to complete
        - Closes server
        - Sets shutdown event
        """
        if self._shutdown_requested:
            return

        self._shutdown_requested = True
        logger.info("Shutting down daemon...")

        # Leave the socket and PID file FIRST, before the drain and before any
        # listener closes (Plan 00648 Task 3.1 review). A client treats a live
        # PID file as "a daemon is there" and skips the lazy start, so a PID
        # file that outlived the listener answered its connect with a refusal
        # and the PreToolUse was denied. With the paths gone first, a hook call
        # arriving during the drain lazy-starts a successor on the same paths,
        # and every call this daemon already accepted is still answered by it.
        # Nothing here removes a path later: by then the successor may own it.
        self._release_runtime_paths()
        # Connections already queued on the listener when the path vanished are
        # accepted (and so counted as active requests) before the drain looks.
        await asyncio.sleep(Timeout.DAEMON_BACKLOG_SETTLE)

        # Wait for active requests to complete, for at most the drain budget
        # `stop`'s SIGTERM grace (Timeout.DAEMON_SIGTERM_GRACE) is derived from.
        if self._active_requests > 0:
            logger.info("Waiting for %d active requests...", self._active_requests)
            loop = asyncio.get_running_loop()
            drain_until = loop.time() + Timeout.DAEMON_ACTIVE_REQUEST_DRAIN
            while self._active_requests > 0 and loop.time() < drain_until:
                await asyncio.sleep(Timeout.DAEMON_ACTIVE_REQUEST_DRAIN_POLL)

        # Pending debounced triggers are dropped, not flushed: they live in
        # memory only and the next event for each key re-triggers it.
        shutdown_debouncer()

        # The relay repair this daemon started is its child: end it and its
        # processes and wait, so nothing writes under the project once stop
        # returns (Plan 00608). Blocking (bounded), so off the event loop.
        # Imported here: the install package imports this module at load time.
        from claude_code_hooks_daemon.install.relay_repair import stop_owned_repairs

        # On a pool of its own: the loop's default executor may be full of
        # handler threads the drain abandoned, and queueing behind them would
        # put an unbounded wait ahead of a bounded one.
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="repair-stop") as pool:
            stopped = await asyncio.get_running_loop().run_in_executor(pool, stop_owned_repairs)
        if stopped:
            logger.info("Stopped relay repair process(es) %s", stopped)

        # Close the legacy listener and, Plan 00290, every per-event listener
        # (its events dir was removed with the other runtime paths; none when
        # that transport was never enabled). A connection still open after the
        # grace is aborted, so the drain ends inside its draining marker's life.
        listeners = [*([self.server] if self.server else []), *self._event_servers.values()]
        await close_listeners_within(
            listeners, self._open_writers, Timeout.DAEMON_CONNECTION_CLOSE_GRACE
        )
        self._event_servers = {}

        # Drained and closed: nothing is in flight, so the marker has done its job.
        pid_file_path = self.config.pid_file_path_obj
        if pid_file_path is not None:
            clear_draining(pid_file_path, os.getpid())

        # started_event marks "is currently live", not "has started at
        # least once" -- clear it so a caller polling `is_set()` observes
        # the stop (Plan 00466 N39 review1 MEDIUM-2).
        self.started_event.clear()

        # Signal shutdown complete
        self.shutdown_event.set()

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        """Handle incoming client connection.

        Args:
            reader: Stream reader for incoming data
            writer: Stream writer for outgoing data
        """
        self._active_requests += 1
        self._open_writers.add(writer)
        self.last_activity = time.time()

        # Held outside the try so the dead-peer branch can tell an undelivered
        # BLOCKING decision from an undelivered allow. Still None if the peer
        # vanished before a response was produced.
        response: dict[str, Any] | None = None

        try:
            # Read request (newline-delimited JSON)
            try:
                request_data = await reader.readline()
            except ValueError as e:
                # `readline()` re-raises asyncio's LimitOverrunError as a bare
                # ValueError once the line exceeds `SocketLimit.REQUEST_
                # BUFFER_BYTES` (Plan 00466 N40 m5). The sender's write may
                # still be landing in the OS socket buffer at this point --
                # writing a response and closing without draining it first
                # can make a Unix domain socket RST instead of cleanly
                # FIN-closing, and the client then sees a bare
                # BrokenPipeError/ConnectionResetError with NO response at
                # all, indistinguishable from the daemon having crashed. Drain
                # first so the response actually arrives, and
                # `.claude/init.sh`'s existing malformed_response handling
                # (which fails CLOSED for PreToolUse) gets a real response to
                # act on instead of nothing.
                logger.warning("Oversized request on legacy socket: %s", e)
                await self._drain_oversized_request(reader)
                with contextlib.suppress(BrokenPipeError, ConnectionResetError, OSError):
                    error_response = {
                        "error": f"request exceeds {SocketLimit.REQUEST_BUFFER_BYTES} bytes"
                    }
                    writer.write((json.dumps(error_response) + "\n").encode())
                    await writer.drain()
            else:
                if not request_data:
                    logger.warning("Received empty request")
                else:
                    # Plan 00466 N40 M1: arrival is HERE, before
                    # `_process_request`'s own `run_in_executor` queueing
                    # delay -- see the matching note in `_handle_event_client`.
                    arrival_time = time.perf_counter()

                    # Parse and process request
                    start_time = time.time()
                    response = await self._process_request(
                        request_data.decode(),
                        arrival_time=arrival_time,
                        peer=_peer_pid(writer),
                    )
                    elapsed_ms = (time.time() - start_time) * 1000

                    # Note: timing_ms removed - Claude Code schema doesn't
                    # accept it as top-level field. Timing is logged below for
                    # internal metrics only.

                    # Send response
                    response_json = json.dumps(response) + "\n"

                    # DEBUG: log responses that actually block or interrupt the
                    # user. Read structurally from the decision fields — see
                    # is_blocking_response for why a substring test over the
                    # serialised response is not the same question.
                    if is_blocking_response(response):
                        log_blocking_response(
                            response_json, debug_enabled=logger.isEnabledFor(logging.DEBUG)
                        )

                    writer.write(response_json.encode())
                    await writer.drain()

                    logger.debug("Request processed in %.2fms", elapsed_ms)

        except (BrokenPipeError, ConnectionResetError):
            # A peer that hung up is not a daemon fault, and this is the common
            # case on a restart or a forwarder timeout. Routing it through the
            # generic handler below logged an ERROR with a traceback, and the
            # attempt to report that failure back down the SAME dead socket
            # added a second one — noise in the very channel the project's docs
            # point at (`hooks-daemon logs | grep -i error`). Classified here
            # instead: reported, never silently swallowed, and no error
            # response is written to a socket already known to be gone.
            self._log_lost_peer(response)

        except Exception as e:
            logger.exception("Error handling client: %s", e)
            error_response = {"error": str(e)}
            # Reaching this branch is often itself caused by a dead peer, so the
            # error-report write/drain can fail (BrokenPipeError /
            # ConnectionResetError). Contain that second failure so it cannot
            # escape the handler as an unretrieved task exception (Finding #48);
            # the connection is still closed cleanly in finally.
            with contextlib.suppress(OSError):
                writer.write((json.dumps(error_response) + "\n").encode())
                await writer.drain()

        finally:
            self._active_requests -= 1
            self._open_writers.discard(writer)
            await self._close_writer(writer)

    @staticmethod
    async def _close_writer(writer: asyncio.StreamWriter) -> None:
        """Close a client connection, tolerating a peer that already hung up.

        ``wait_closed()`` re-raises the transport's stored error, so a peer
        that vanished mid-response made the same BrokenPipeError the handler
        already classified escape the ``finally`` block as an unretrieved task
        exception. A hang-up during close is not a daemon fault: it is
        recorded at DEBUG and the connection is already gone.
        """
        writer.close()
        try:
            await writer.wait_closed()
        except (BrokenPipeError, ConnectionResetError) as exc:
            log_and_continue(
                logger,
                exc,
                reason=(
                    "the client hung up while its connection was closing; the response was "
                    "already delivered or abandoned, so there is nothing left to do"
                ),
                level=logging.DEBUG,
            )

    @staticmethod
    def _log_lost_peer(response: dict[str, Any] | None) -> None:
        """Report a client that vanished before its response was delivered.

        The level carries the one thing that actually differs between these
        disconnects. An undelivered ALLOW gated nothing, so it is routine. An
        undelivered BLOCKING decision means Claude Code never received the
        deny — the tool call was not gated by this daemon — which is worth
        surfacing even though the daemon itself did nothing wrong.

        Args:
            response: The response that was being delivered, or ``None`` when
                the peer went away before one existed.
        """
        if response is not None and is_blocking_response(response):
            logger.warning(
                "Client disconnected before receiving a BLOCKING response — the "
                "decision was not delivered, so the tool call was not gated. "
                "Usually a forwarder timeout or a daemon restart mid-request."
            )
        else:
            logger.debug("Client disconnected before its response was delivered.")

    def _capture_payload_best_effort(self, event: str, hook_input: dict[str, Any]) -> None:
        """Capture the raw hook payload when dogfooding capture is enabled.

        Plan 00158. Fail-open by design: payload capture is a dogfooding aid, so a
        capture failure must NEVER break hook dispatch (which carries safety-critical
        handlers). OSError (unwritable dir) and RuntimeError (ProjectContext not
        initialised in non-daemon callers / unit tests) are logged at warning level —
        never silently swallowed — and dispatch continues. Same sanctioned fail-open
        contract as context_sidecar._write_sidecar and compaction_signal._write_signal.
        """
        capture_cfg = self.config.payload_capture
        if not capture_cfg.enabled:
            return
        try:
            capture_payload(
                enabled=True,
                events=capture_cfg.events,
                capture_dir=resolve_capture_dir(
                    capture_cfg.dir, ProjectContext.daemon_untracked_dir()
                ),
                event=event,
                hook_input=hook_input,
                # Plan 00201: a secret pasted into a Write/Edit payload must
                # never survive into this dogfooding capture file.
                secret_terms=get_active_secret_terms(),
                # Plan 00272 Task 4-5: a residual-route read that reaches this
                # far must not land verbatim in a dogfooding capture file.
                protected_patterns=sfm.resolve_configured_patterns(),
            )
        except (OSError, RuntimeError) as exc:
            log_and_continue(
                logger,
                exc,
                reason=f"payload capture is a dogfooding aid; a failed capture of {event} loses only that debug record and must never fail the hook it observes",
            )

    async def _process_request(
        self,
        request_data: str | dict[str, Any],
        *,
        arrival_time: float | None = None,
        peer: tuple[int | None, str | None] | None = None,
    ) -> dict[str, Any]:
        """Process incoming hook request.

        Args:
            request_data: JSON-encoded request string, or the request already
                decoded (the event-socket path parses the payload itself, so it
                hands the envelope over without an encode and decode round trip,
                Plan 00652 H4). The decoded form is used as is, not copied.
            peer: ``_peer_pid`` result of the legacy socket connection. When given,
                the payload's ``hooks_daemon_peer_pid`` is replaced by it (any
                caller-supplied value is dropped); the event-socket path stamps
                before it gets here and passes None.
            arrival_time: ``time.perf_counter()`` reading taken at request
                arrival (Plan 00466 N40 M1), from BEFORE this coroutine was
                even scheduled -- see the callers' own notes. None (the
                default) leaves the chain deadline measured from wherever
                the request happens to actually start executing.

        Returns:
            Response dictionary with result or error
        """
        if isinstance(request_data, dict):
            request: Any = request_data
        else:
            try:
                request = json.loads(request_data)
            except json.JSONDecodeError as e:
                logger.error("Malformed JSON request: %s", e)
                return {"error": f"Malformed JSON: {e}"}

        # Extract request fields
        request_id = request.get("request_id")
        event = request.get("event")
        hook_input = request.get("hook_input")

        # Validate required fields
        if not event:
            error_msg = "Missing required field: event"
            logger.error(error_msg)
            response: dict[str, Any] = {"error": error_msg}
            if request_id:
                response["request_id"] = request_id
            return response

        if not hook_input:
            error_msg = "Missing required field: hook_input"
            logger.error(error_msg)
            response = {"error": error_msg}
            if request_id:
                response["request_id"] = request_id
            return response

        # Handle system events (logs, status, health, handlers)
        if event == "_system":
            return self._handle_system_request(hook_input, request_id)

        if peer is not None:
            _set_peer_pid(hook_input, *peer)
            # The legacy socket's peer is as known as the event socket's, so it
            # gets the same session PATH stamp (and the same removal of a
            # caller-supplied value); an unknown peer stamps nothing.
            _stamp_session_path(hook_input, _read_peer_environ(peer))
            # Only the legacy socket passes a peer: the bash forwarder's own path.
            self._arrivals.record(ArrivalPath.FORWARDER)

        # Plan 00158: opt-in daemon-side payload capture for dogfooding.
        self._capture_payload_best_effort(event, hook_input)

        # INPUT VALIDATION - Validate hook_input structure before dispatch
        if self._should_validate_input():
            validation_errors = self._validate_hook_input(event, hook_input)
            if validation_errors:
                # Log validation errors
                if self._is_strict_validation():
                    logger.error(
                        "Input validation failed for %s (strict mode): %s",
                        event,
                        validation_errors,
                    )
                    # Strict mode: return error, don't dispatch
                    return self._validation_error_response(event, validation_errors, request_id)
                else:
                    # Fail-open: log warning and continue
                    if self.config.input_validation.log_validation_errors:
                        logger.warning(
                            "Input validation failed for %s (continuing): %s",
                            event,
                            validation_errors,
                        )

        # Process with appropriate controller
        loop = asyncio.get_running_loop()
        peer_pid = hook_input.get(HookInputField.PEER_PID) if isinstance(hook_input, dict) else None

        if self._is_new_controller and isinstance(self.controller, Controller):
            # New DaemonController - use process_request directly. `partial`
            # carries `arrival_time` through run_in_executor, which only accepts
            # positional args for the target callable (Plan 00466 N40 M1).
            result: dict[str, Any] = await loop.run_in_executor(
                None,
                partial(
                    call_bound_to_peer,
                    peer_pid,
                    partial(self.controller.process_request, request, arrival_time=arrival_time),
                ),
            )
            if request_id:
                result["request_id"] = request_id
            return result
        elif isinstance(self.controller, LegacyController):
            # Legacy FrontController - dispatch and convert result
            hook_result = await loop.run_in_executor(
                None,
                partial(
                    call_bound_to_peer,
                    peer_pid,
                    partial(self.controller.dispatch, hook_input),
                ),
            )

            # Build response (don't wrap in "result" - to_json already returns correct format)
            stop_hook_active = bool(
                hook_input.get("stop_hook_active") or hook_input.get("stopHookActive")
            )
            response_dict: dict[str, Any] = hook_result.to_json(
                event,
                stop_hook_active=stop_hook_active,
                terminal_columns=hook_input.get(HookInputField.TERMINAL_COLUMNS),
            )
            if request_id:
                response_dict["request_id"] = request_id
            return response_dict
        else:
            return {"error": "Unknown controller type"}

    def _with_event_socket_skips(self, health: dict[str, Any]) -> dict[str, Any]:
        """Add the per-event sockets this daemon could not bind to ``health``.

        The server owns the sockets, so it adds this reason itself; the
        controller's reasons are kept as they are. A skipped event falls back
        to the bash forwarder, so the relay does nothing for it
        (Plan 00466 N24 review 2 P1).
        """
        if not self._event_socket_skips:
            return health
        reasons = [*health.get("degraded_reasons", []), "event_sockets"]
        return {
            **health,
            "status": "degraded",
            "degraded_reasons": reasons,
            "event_socket_skips": [
                {"event": event, "reason": reason}
                for event, reason in self._event_socket_skips.items()
            ],
        }

    def _handle_system_request(
        self, hook_input: dict[str, Any], request_id: str | None
    ) -> dict[str, Any]:
        """Handle internal system requests (logs, health, handlers, etc.).

        Args:
            hook_input: Request data with 'action' field
            request_id: Optional request ID

        Returns:
            Response dictionary
        """
        action = hook_input.get("action")
        response: dict[str, Any]

        if action == "get_logs":
            count = hook_input.get("count")
            level = hook_input.get("level")
            elide_arguments = bool(hook_input.get("elide_arguments", False))
            logs, total = read_memory_logs(count, level, elide_arguments=elide_arguments)
            result = {
                "logs": logs,
                "count": get_log_count(),
                "total": total,
                "run": _memory_log_handler.run_id if _memory_log_handler else "",
            }
            response = {"result": result}

        elif action == "health":
            if self._is_new_controller and isinstance(self.controller, Controller):
                health_result = self.controller.get_health()
            else:
                health_result = {
                    "status": "healthy",
                    "initialised": True,
                    "stats": {"uptime_seconds": 0, "requests_processed": 0},
                    "handlers": {},
                }
            response = {
                "result": {
                    **self._with_event_socket_skips(health_result),
                    "arrival_paths": self._arrivals.to_dict(),
                    # Bound at import, so it is the version loaded, not the one installed since.
                    "version": __version__,
                }
            }

        elif action == "handlers":
            if self._is_new_controller and isinstance(self.controller, Controller):
                handlers = self.controller.get_handlers()
            else:
                handlers = {}
            response = {"result": {"handlers": handlers}}

        elif action == IDENTITY_ACTION:
            try:
                project_root = str(ProjectContext.project_root())
            except RuntimeError as exc:
                logger.warning("Asked for this daemon's identity, with no project to name: %s", exc)
                response = {"error": f"no project to name: {exc}"}
            else:
                response = {"result": {"project_root": project_root, "pid": os.getpid()}}

        elif action == ModeConstant.ACTION_GET_MODE:
            if self._is_new_controller and isinstance(self.controller, Controller):
                mode_result = self.controller.get_mode()
            else:
                mode_result = {
                    ModeConstant.KEY_MODE: DaemonMode.DEFAULT.value,
                    ModeConstant.KEY_CUSTOM_MESSAGE: None,
                }
            response = {"result": mode_result}

        elif action == ModeConstant.ACTION_SET_MODE:
            mode_str = hook_input.get(ModeConstant.KEY_MODE)
            if mode_str is None:
                response = {"error": "Missing 'mode' field in set_mode request"}
            else:
                try:
                    mode = DaemonMode(mode_str)
                except ValueError:
                    valid_modes = ", ".join(m.value for m in DaemonMode)
                    response = {"error": f"Invalid mode: '{mode_str}'. Valid modes: {valid_modes}"}
                else:
                    custom_message = hook_input.get(ModeConstant.KEY_CUSTOM_MESSAGE)
                    if self._is_new_controller and isinstance(self.controller, Controller):
                        changed = self.controller.set_mode(mode, custom_message=custom_message)
                    else:
                        changed = False
                    status = (
                        ModeConstant.STATUS_CHANGED if changed else ModeConstant.STATUS_UNCHANGED
                    )
                    mode_info = (
                        self.controller.get_mode()
                        if self._is_new_controller and isinstance(self.controller, Controller)
                        else {
                            ModeConstant.KEY_MODE: mode_str,
                            ModeConstant.KEY_CUSTOM_MESSAGE: custom_message,
                        }
                    )
                    response = {
                        "result": {
                            ModeConstant.KEY_STATUS: status,
                            **mode_info,
                        }
                    }

        elif action in SessionModeIPC.ACTIONS:
            response = handle_session_mode_action(str(action), hook_input)

        elif action == "log_marker":
            # Log a boundary marker message
            message = hook_input.get(HookInputField.MESSAGE, "MARKER")
            logger.info(f"=== {message} ===")
            response = {"result": {"status": "logged", "message": message}}

        else:
            error_msg = f"Unknown system action: {action}"
            logger.warning(error_msg)
            response = {"error": error_msg}

        if request_id:
            response["request_id"] = request_id
        return response

    async def _write_pid_file(self) -> None:
        """Write current process PID to PID file (Plan 00127 — async).

        REDUNDANT backstop over the authoritative socket gate in
        :meth:`_reuse_or_clear_socket`. In the production flow this method is
        called from :meth:`_acquire_socket_and_bind` only AFTER
        ``_reuse_or_clear_socket`` has returned — by which point the socket file
        is absent (it either never existed or was unlinked as NOT_LIVE), so the
        ``_probe_socket_live`` check below resolves to NOT_LIVE and the reuse
        branch does not fire. The effective live-incumbent reuse decision is made
        upstream in ``_reuse_or_clear_socket``; this guard is retained as
        defence-in-depth for any caller that invokes ``_write_pid_file`` outside
        that sequence (e.g. direct unit tests).

        It awaits the real :func:`_probe_socket_liveness` rather than the SYNC
        ``_socket_is_live`` (which returns False unconditionally inside a running
        loop), so the guard is at least correct where it is reachable. A live
        incumbent PID that ALSO owns a live socket -> raise
        :class:`DaemonAlreadyRunningError` (reuse); a live PID with a dead socket
        is wedged/half-dead -> overwrite.
        """
        pid_file_path = self.config.pid_file_path_obj
        if not pid_file_path:
            return

        pid = os.getpid()

        # Check for stale PID file. The shared parser (round 5, P4-4): 0 and
        # negative numbers are process groups, and kill(0, 0) succeeds
        # against this daemon's own, so they would read as a live incumbent.
        if pid_file_path.exists():
            try:
                old_pid = parse_pid_text(pid_file_path.read_text())
                if old_pid is None:
                    raise ValueError(f"no pid a daemon could hold in {pid_file_path}")
                # Check if process exists
                try:
                    os.kill(old_pid, 0)  # Signal 0 checks existence
                    # A live incumbent PID whose socket is ALSO live is a healthy
                    # shared daemon — never clobber its PID file. A live PID with
                    # a dead socket is wedged/half-dead: fall through to overwrite.
                    socket_path = self.config.socket_path_obj
                    if socket_path is not None and await _probe_socket_live(socket_path):
                        logger.info(_LOG_LIVE_PID_REUSE, old_pid)
                        raise DaemonAlreadyRunningError(
                            _ERR_DAEMON_ALREADY_RUNNING.format(socket=socket_path)
                        )
                except ProcessLookupError as lookup_error:
                    log_and_continue(
                        logger,
                        lookup_error,
                        reason=f"PID {old_pid} is held by no process, the ordinary stale-PID-file case; the file is overwritten with this daemon's PID just below",
                        level=logging.INFO,
                    )
            except (ValueError, OSError) as e:
                log_and_continue(
                    logger,
                    e,
                    reason="an unreadable or malformed old PID file proves no incumbent daemon, so this daemon overwrites it with its own PID just below",
                )

        # Write current PID
        pid_file_path.parent.mkdir(parents=True, exist_ok=True)
        pid_file_path.write_text(str(pid))
        logger.debug("Wrote PID %d to %s", pid, pid_file_path)
        remove_stale_draining_markers(pid_file_path, Timeout.DAEMON_DRAINING_MARKER_MAX_AGE)
