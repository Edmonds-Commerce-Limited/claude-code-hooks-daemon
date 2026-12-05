"""Nitpick pseudo-event setup function.

Reads the conversation transcript incrementally and extracts new assistant
messages since the last audit. This shared setup runs ONCE per pseudo-event
fire, then all nitpick handlers receive the prepared data.

The setup function is registered with PseudoEventDispatcher and called
when a nitpick trigger fires.
"""

from __future__ import annotations

import json
import logging
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any

from claude_code_hooks_daemon.constants.protocol import HookInputField
from claude_code_hooks_daemon.core.transcript_reader import TranscriptReader
from claude_code_hooks_daemon.nitpick.protocol import NitpickState
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.transcript_stream import ReverseLines, iter_lines

logger = logging.getLogger(__name__)

# A session with no stored offset yet reads from the start of its transcript.
_FILE_START_OFFSET = 0

# Pseudo-event name constant
PSEUDO_EVENT_NAME = "nitpick"

# Transcript entry field holding an ISO-8601 timestamp, e.g.
# "2026-08-07T06:52:34.866Z". Present on real Claude Code transcript entries;
# absent from some fixtures, which is handled fail-open below.
_TIMESTAMP_FIELD = "timestamp"

# Suffix real transcripts use for UTC, which datetime.fromisoformat() did not
# accept before 3.11 and which is cheaper to normalise than to special-case.
_UTC_SUFFIX = "Z"
_UTC_OFFSET = "+00:00"


def _parse_timestamp(stamp: object) -> datetime | None:
    """A transcript timestamp as an aware datetime, or None when absent or unparseable."""
    if not isinstance(stamp, str) or not stamp:
        return None

    written_at: datetime | None = None
    try:
        written_at = datetime.fromisoformat(stamp.replace(_UTC_SUFFIX, _UTC_OFFSET))
    except ValueError as error:
        log_and_continue(
            logger,
            error,
            reason="an unparseable timestamp leaves the record audited (fail open)",
            level=logging.DEBUG,
        )

    if written_at is not None and written_at.tzinfo is None:
        written_at = written_at.replace(tzinfo=UTC)
    return written_at


def _line_timestamp(line: bytes) -> datetime | None:
    """The timestamp of one JSONL line, or None when it is not a record carrying one."""
    data: object = None
    try:
        data = json.loads(line)
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        log_and_continue(
            logger,
            error,
            reason="a line that is not JSON has no timestamp and does not end the scan",
            level=logging.DEBUG,
        )
    if not isinstance(data, dict):
        return None
    return _parse_timestamp(data.get(_TIMESTAMP_FIELD))


class NitpickSetup:
    """Callable setup for the nitpick pseudo-event.

    Maintains per-session NitpickState and uses TranscriptReader for
    incremental transcript reading. Returns enriched hook_input with
    assistant_messages, or None if no new messages to audit.
    """

    __slots__ = ("_meta_lock", "_reader", "_session_locks", "_started_at", "_states")

    def __init__(self, started_at: datetime | None = None) -> None:
        """Initialise with shared transcript reader and empty state map.

        Args:
            started_at: When this daemon process came up. Defaults to now,
                which is correct in production because the dispatcher builds
                this at daemon startup. Injectable so tests need not freeze
                the clock.
        """
        self._reader = TranscriptReader()
        self._states: dict[str, NitpickState] = {}
        self._started_at = started_at or datetime.now(UTC)
        # One lock per session, handed out under a short-held meta lock, so a
        # slow first read in one session never blocks another session.
        self._meta_lock = threading.Lock()
        self._session_locks: dict[str, threading.Lock] = {}

    def __call__(self, hook_input: dict[str, Any], session_id: str) -> dict[str, Any] | None:
        """Read transcript and return enriched hook_input.

        Args:
            hook_input: Original hook input from the real event
            session_id: Current session identifier

        Returns:
            Enriched hook_input with pseudo_event and assistant_messages,
            or None if no new assistant messages to audit.
        """
        transcript_path = hook_input.get(HookInputField.TRANSCRIPT_PATH, "")
        if not transcript_path:
            return None

        # Two triggers for one session can arrive together. The read-and-update
        # of the offset is one step, so a fresh state is scanned and parsed once.
        with self._lock_for(session_id):
            state = self._get_or_create_state(session_id)

            if state.last_byte_offset == _FILE_START_OFFSET:
                state.last_byte_offset = self._first_offset_at_or_after_start(transcript_path)

            # Read new messages incrementally from last byte offset
            new_messages, new_offset = self._reader.read_incremental(
                transcript_path, state.last_byte_offset
            )

            # Update byte offset
            state.last_byte_offset = new_offset

        # Filter to assistant messages only
        assistant_messages = TranscriptReader.filter_assistant_messages(new_messages)

        # Drop anything written before this daemon process started (Plan 00224).
        # NitpickState is in-memory, so a restart resets last_byte_offset to 0
        # and this setup would otherwise re-audit the WHOLE transcript and
        # replay every finding the previous daemon already reported. The offset
        # alone cannot prevent that: a genuinely NEW session also starts at 0,
        # and its existing messages SHOULD be audited. The message timestamp
        # against our own start time is what separates the two.
        assistant_messages = [
            message for message in assistant_messages if self._is_after_start(message)
        ]

        if not assistant_messages:
            return None

        # Update last audited UUID
        last_msg = assistant_messages[-1]
        if last_msg.uuid:
            state.last_audited_uuid = last_msg.uuid

        # Build enriched hook_input
        enriched: dict[str, Any] = {
            **hook_input,
            "pseudo_event": PSEUDO_EVENT_NAME,
            "assistant_messages": [
                {"uuid": msg.uuid or "", "content": msg.content} for msg in assistant_messages
            ],
        }

        return enriched

    def _is_after_start(self, message: Any) -> bool:
        """Whether ``message`` was written at or after this daemon started.

        Fails OPEN. An entry with no timestamp, or one that cannot be parsed,
        is audited — a redundant advisory is a far smaller harm than a finding
        silently dropped, and some fixtures carry no timestamp at all.
        """
        raw = getattr(message, "raw", None) or {}
        written_at = _parse_timestamp(raw.get(_TIMESTAMP_FIELD))
        return written_at is None or written_at >= self._started_at

    def _first_offset_at_or_after_start(self, transcript_path: str) -> int:
        """Byte offset of the first record written at or after the daemon start.

        Scans the transcript backwards one bounded chunk at a time, parsing one
        line at a time, and stops at the first record older than the start, so
        the records written before the daemon started are never held in memory.
        A line with no usable timestamp does not stop the scan: it is audited,
        as ``_is_after_start`` audits it. Reaching byte 0 returns 0.

        A transcript whose first record is already at or after the start is a
        new session: it returns 0 without the backward scan.

        The boundary assumes timestamps never decrease down the file. Records
        before the newest pre-start record are not read, so a record stamped
        after the start but written before an older-stamped one is not
        audited, and neither is a record with no timestamp that sits before
        the boundary. Records after the boundary are all audited, timestamped
        or not.
        """
        path = Path(transcript_path)
        try:
            size = path.stat().st_size
            with path.open("rb") as handle:
                if self._first_record_is_after_start(handle, size):
                    return _FILE_START_OFFSET
                cursor = size
                boundary = size
                for line in ReverseLines(handle, size):
                    line_start = cursor - len(line)
                    cursor = line_start - 1
                    if line.strip():
                        written_at = _line_timestamp(line)
                        if written_at is not None and written_at < self._started_at:
                            return boundary
                    boundary = line_start
        except OSError as error:
            log_and_continue(
                logger,
                error,
                reason=f"an unreadable {path} falls back to reading from byte 0, as before",
                level=logging.DEBUG,
            )
            return _FILE_START_OFFSET
        return _FILE_START_OFFSET

    def _first_record_is_after_start(self, handle: IO[bytes], size: int) -> bool:
        """Whether the first non-blank line carries a timestamp at or after the start.

        Reads forward from byte 0 and stops at that line, so only one line is
        held. A first record with no usable timestamp answers False.
        """
        for raw in iter_lines(handle, _FILE_START_OFFSET, size):
            if not raw.data.strip():
                continue
            written_at = _line_timestamp(raw.data)
            return written_at is not None and written_at >= self._started_at
        return False

    def _lock_for(self, session_id: str) -> threading.Lock:
        """The lock serialising one session's read-and-update of its offset."""
        with self._meta_lock:
            lock = self._session_locks.get(session_id)
            if lock is None:
                lock = self._session_locks[session_id] = threading.Lock()
            return lock

    def get_state(self, session_id: str) -> NitpickState | None:
        """Get the NitpickState for a session (for testing/inspection).

        Args:
            session_id: Session identifier

        Returns:
            NitpickState if exists, None otherwise
        """
        return self._states.get(session_id)

    def _get_or_create_state(self, session_id: str) -> NitpickState:
        """Get or create NitpickState for a session.

        Args:
            session_id: Session identifier

        Returns:
            NitpickState for the session
        """
        with self._meta_lock:
            if session_id not in self._states:
                self._states[session_id] = NitpickState()
            return self._states[session_id]
