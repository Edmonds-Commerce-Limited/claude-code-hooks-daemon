"""Latest subscription-usage snapshot, kept from the Status event (Plan 00479).

Every Status payload on a claude.ai Pro or Max session carries
``rate_limits.five_hour`` and ``rate_limits.seven_day``, each with
``used_percentage`` (0 to 100, possibly fractional) and ``resets_at`` (epoch
seconds). No other hook event carries usage, so the daemon keeps the last
reading here for every handler that wants it: the status-line segment today,
a host usage ceiling later.

Behind a Claude apps gateway the payload also carries ``rate_limits.spend_limit``
(same two fields, but ``used_percentage`` runs past 100 once the limit is
exceeded). It is kept as a third window, ``UsageSnapshot.spend_limit``; it is
a dollar budget, not a subscription window, so it never feeds
:meth:`UsageSnapshot.highest_used_percentage`. Its optional ``used_usd``,
``limit_usd`` and ``period`` fields are not read.

**Usage is account-wide**, not per-session, so there is ONE snapshot and not
one per session. Two copies of it exist:

- in memory, on the :class:`UsageTracker` the data layer owns (the hot copy);
- in ``{daemon_untracked_dir}/usage-snapshot.json`` (the host-wide copy), so a
  freshly restarted daemon, or a handler asked before any Status event has
  arrived, still has the last reading. The file names the host that wrote it: a
  container and its host can share a checkout and not the account, so a daemon
  never falls back to the reading of a daemon on another host (#1166).

**A window past its ``resets_at`` reads as absent.** The percentage stops
describing the account the moment the window rolls over, and a stale high
reading must never look like a live one. Expiry is applied when the snapshot
is READ, against the clock the reader supplies, so a snapshot that was fresh
when stored expires on its own.

**An event without usage changes nothing.** A payload before the session's
first response, or on a plan that has no usage data, must not erase a good
reading another session has already supplied. A payload carrying one window
updates that window and leaves the other alone.

**Usage history.** Each CHANGE of the subscription readings is also appended as one
JSON line to ``usage-history.jsonl`` beside the snapshot file, keyed by the weekly
window's ``resets_at`` (``weekly_resets_at``), which tells accounts apart without
naming them: the file holds percentages and reset times only. An unchanged reading,
a heartbeat and a restart that re-reads the same figures append nothing, and the
file is trimmed to its newest ``MAX_HISTORY_LINES`` lines (Plan 00479 Task 9.6).

**Persistence fails open.** The file is written atomically (private temp file
then ``replace``), only when the reading changed or a heartbeat has elapsed
(the Status event arrives about once a second), and an I/O failure is logged
once per attempt and never raised: the in-memory copy stays authoritative.
"""

import hashlib
import json
import logging
import math
import socket
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.temp_names import unique_temp_path

logger = logging.getLogger(__name__)

#: Payload key carrying the usage windows.
RATE_LIMITS_KEY: Final[str] = "rate_limits"

#: Window keys, as the payload and the persisted file spell them.
FIVE_HOUR_KEY: Final[str] = "five_hour"
SEVEN_DAY_KEY: Final[str] = "seven_day"
SPEND_LIMIT_KEY: Final[str] = "spend_limit"

_USED_PERCENTAGE: Final[str] = "used_percentage"
_RESETS_AT: Final[str] = "resets_at"
_OBSERVED_AT: Final[str] = "observed_at"
#: The persisted key naming the host whose daemon wrote the file, and its length.
_WRITER: Final[str] = "writer"
_WRITER_MARK_CHARS: Final[int] = 16

#: File name of the host-wide copy, directly under the daemon untracked dir.
STATE_FILE_NAME: Final[str] = "usage-snapshot.json"

#: File name of the append-only usage history, beside the snapshot file.
HISTORY_FILE_NAME: Final[str] = "usage-history.jsonl"

#: The history keeps at most this many lines; the oldest are trimmed first.
MAX_HISTORY_LINES: Final[int] = 2000

#: Once the history passes ``MAX_HISTORY_LINES`` it is rewritten down to this many lines,
#: so the rewrite happens once per ``MAX - TRIMMED`` appends rather than on every append.
TRIMMED_HISTORY_LINES: Final[int] = 1500

#: The duplicate check reads this many bytes from the end of the file, which holds
#: the whole last record.
_TAIL_BYTES: Final[int] = 4096

#: Seeding the rise meter reads this many bytes from the end of the file: several
#: hundred records, far more than the meter's thirty-minute lookback holds.
_SEED_TAIL_BYTES: Final[int] = 65536

#: A record is never shorter than this, so a file smaller than
#: ``MAX_HISTORY_LINES * _MIN_RECORD_BYTES`` cannot be over the bound and is not counted.
_MIN_RECORD_BYTES: Final[int] = 64

#: An unchanged reading is re-persisted after this many seconds, so the file's
#: ``observed_at`` stays a usable freshness signal for a reader.
PERSIST_HEARTBEAT_SECONDS: Final[float] = 60.0

_MAX_PERCENT: Final[float] = 100.0

#: Upper bound on a gateway spend percentage. The limit may be exceeded, so 100 is not a
#: ceiling there, but a value past this is not a reading (and would render absurdly).
MAX_SPEND_PERCENT: Final[float] = 10_000.0


@dataclass(frozen=True)
class UsageWindow:
    """One usage window as last reported.

    Attributes:
        used_percentage: Share of the window used, 0 to 100.
        resets_at: Epoch seconds at which the window rolls over.
        observed_at: Epoch seconds at which the daemon saw this reading.
    """

    used_percentage: float
    resets_at: int
    observed_at: float

    def seconds_until_reset(self, now: float) -> int:
        """Whole seconds until ``resets_at``, never negative."""
        return max(int(self.resets_at - now), 0)


@dataclass(frozen=True)
class UsageSnapshot:
    """The live usage windows; a window that is absent or expired is ``None``."""

    five_hour: UsageWindow | None
    seven_day: UsageWindow | None
    spend_limit: UsageWindow | None = None

    def highest_used_percentage(self) -> float | None:
        """The larger used percentage of the present subscription windows, or None.

        The gateway spend limit is deliberately excluded: it is a dollar budget,
        not a subscription window, and a usage ceiling is set against the windows.
        """
        values = [w.used_percentage for w in (self.five_hour, self.seven_day) if w is not None]
        return max(values) if values else None


def _parse_window(
    raw: object, observed_at: float, *, may_exceed_max: bool = False
) -> UsageWindow | None:
    """A validated window, or None when the payload value cannot be trusted.

    ``may_exceed_max`` admits a percentage above 100, up to :data:`MAX_SPEND_PERCENT`
    (the gateway spend limit).
    """
    if not isinstance(raw, dict):
        return None
    pct = raw.get(_USED_PERCENTAGE)
    resets_at = raw.get(_RESETS_AT)
    if isinstance(pct, bool) or not isinstance(pct, (int, float)):
        return None
    if isinstance(resets_at, bool) or not isinstance(resets_at, (int, float)):
        return None
    if (
        not math.isfinite(pct)
        or pct < 0.0
        or pct > (MAX_SPEND_PERCENT if may_exceed_max else _MAX_PERCENT)
    ):
        return None
    if not math.isfinite(resets_at) or resets_at <= 0:
        return None
    return UsageWindow(float(pct), int(resets_at), observed_at)


def _parse_persisted_window(raw: object, *, may_exceed_max: bool = False) -> UsageWindow | None:
    """A window read back from the state file (which also carries ``observed_at``)."""
    if not isinstance(raw, dict):
        return None
    observed = raw.get(_OBSERVED_AT)
    if isinstance(observed, bool) or not isinstance(observed, (int, float)):
        return None
    return _parse_window(raw, float(observed), may_exceed_max=may_exceed_max)


def _window_to_json(window: UsageWindow) -> dict[str, float | int]:
    return {
        _USED_PERCENTAGE: window.used_percentage,
        _RESETS_AT: window.resets_at,
        _OBSERVED_AT: window.observed_at,
    }


def _live(window: UsageWindow | None, now: float) -> UsageWindow | None:
    """``window`` unless it has reached its reset instant."""
    if window is None or window.resets_at <= now:
        return None
    return window


_Windows = tuple[UsageWindow | None, UsageWindow | None, UsageWindow | None]


def _writer_mark() -> str:
    """This host as the snapshot file names it: a digest, so the file holds no host name."""
    return hashlib.sha256(socket.gethostname().encode("utf-8")).hexdigest()[:_WRITER_MARK_CHARS]


def _read_file(state_file: Path, *, any_writer: bool) -> _Windows:
    """The persisted (5h, 7d, spend) windows, or all None when the file is absent or unusable.

    So it is for a file a daemon on another host wrote, unless ``any_writer``."""
    try:
        data: Any = json.loads(state_file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return (None, None, None)
    except (OSError, ValueError) as exc:
        logger.debug("Usage snapshot file unreadable (%s): %s", state_file, exc)
        return (None, None, None)
    if not isinstance(data, dict):
        return (None, None, None)
    if not any_writer and data.get(_WRITER, _writer_mark()) != _writer_mark():
        logger.debug("Usage snapshot of a daemon on another host is not used: %s", state_file)
        return (None, None, None)
    return (
        _parse_persisted_window(data.get(FIVE_HOUR_KEY)),
        _parse_persisted_window(data.get(SEVEN_DAY_KEY)),
        _parse_persisted_window(data.get(SPEND_LIMIT_KEY), may_exceed_max=True),
    )


def _write_state_file(state_file: Path, payload: dict[str, dict[str, float | int] | str]) -> bool:
    """Atomically replace ``state_file`` with ``payload``; False when the disk refused.

    Private temp file then ``replace``, so a concurrent reader (another daemon
    on the host) never sees a half-written file.
    """
    tmp_path = unique_temp_path(state_file)
    try:
        state_file.parent.mkdir(parents=True, exist_ok=True)
        tmp_path.write_text(json.dumps(payload), encoding="utf-8")
        tmp_path.replace(state_file)
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason=(
                f"Could not persist usage snapshot to {state_file}; the caller is told through "
                "the False return and a lost snapshot only delays the next usage reading"
            ),
        )
        _discard_temp_file(tmp_path)
        return False
    return True


def _discard_temp_file(tmp_path: Path) -> bool:
    """Remove a temp file a failed write left behind; False when it could not be removed.

    The write failure is already reported, so a failed cleanup is logged at
    debug level only (it usually means the temp file was never created).
    """
    try:
        tmp_path.unlink(missing_ok=True)
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason=(
                f"Could not remove usage snapshot temp file {tmp_path}; the write failure that "
                "left it is already reported and the file usually never existed"
            ),
            level=logging.DEBUG,
        )
        return False
    return True


def _history_record(
    five: UsageWindow | None, seven: UsageWindow | None, now: float
) -> dict[str, Any]:
    """One history line: the subscription readings and the weekly reset that keys them."""
    record: dict[str, Any] = {
        "observed_at": now,
        "weekly_resets_at": seven.resets_at if seven else None,
    }
    for name, window in ((FIVE_HOUR_KEY, five), (SEVEN_DAY_KEY, seven)):
        if window is not None:
            record[name] = {_USED_PERCENTAGE: window.used_percentage, _RESETS_AT: window.resets_at}
    return record


def _same_readings(old: object, new: dict[str, Any]) -> bool:
    """True when ``old`` (a parsed history line) holds the same readings as ``new``."""
    if not isinstance(old, dict):
        return False
    return all(old.get(key) == new.get(key) for key in (FIVE_HOUR_KEY, SEVEN_DAY_KEY))


def _read_tail(history_file: Path, tail_bytes: int = _TAIL_BYTES) -> tuple[bytes, int]:
    """The last ``tail_bytes`` of the file and its size; ``(b"", 0)`` when it is absent."""
    try:
        with history_file.open("rb") as handle:
            size = handle.seek(0, 2)
            handle.seek(max(size - tail_bytes, 0))
            return handle.read(), size
    except FileNotFoundError:
        return b"", 0


def _history_line_record(raw: bytes, weekly_resets_at: int, since: float) -> dict[str, Any] | None:
    """The parsed history line when it is one of this account's readings since ``since``."""
    record: object = None
    try:
        record = json.loads(raw)
    except ValueError as exc:
        log_and_continue(
            logger,
            exc,
            reason="a usage history line is torn or malformed; it is skipped when seeding the rise meter",
            level=logging.DEBUG,
        )
    if not isinstance(record, dict) or record.get("weekly_resets_at") != weekly_resets_at:
        return None
    observed_at = record.get(_OBSERVED_AT)
    if isinstance(observed_at, bool) or not isinstance(observed_at, int | float):
        return None
    return record if observed_at >= since else None


def read_recent_history(
    history_file: Path, weekly_resets_at: int, since: float
) -> list[dict[str, Any]]:
    """This account's history lines observed at or after ``since``, oldest first.

    Only the last ``_SEED_TAIL_BYTES`` of the file are read, never the whole file, and a
    first line the tail cut in half is dropped. Lines for another weekly reset (another
    account) and torn or malformed lines are skipped. A missing or unreadable file gives
    an empty list; the failure is logged and never raised, because the history is optional.
    """
    try:
        tail, size = _read_tail(history_file, _SEED_TAIL_BYTES)
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason=(
                f"Could not read usage history {history_file}; the rise meter starts empty, "
                "as it did before the history existed"
            ),
        )
        return []
    lines = tail.splitlines()
    if size > _SEED_TAIL_BYTES and lines:
        lines = lines[1:]
    records = (_history_line_record(line, weekly_resets_at, since) for line in lines if line)
    return [record for record in records if record is not None]


def _repeats_last_line(tail: bytes, record: dict[str, Any], history_file: Path) -> bool:
    """True when the last complete line of ``tail`` holds the same readings as ``record``."""
    last = tail.rstrip(b"\n").rsplit(b"\n", 1)[-1]
    if not last:
        return False
    try:
        return _same_readings(json.loads(last), record)
    except ValueError as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"usage history tail in {history_file} is not one JSON line (a torn write); appending the new record anyway",
            level=logging.DEBUG,
        )
        return False


def _trimmed_lines(history_file: Path, size: int, new_line: str) -> list[str] | None:
    """The lines to rewrite the file down to when ``new_line`` would pass the bound, else None.

    The file is only read in full when it is large enough to be over the bound at all.
    """
    if size < MAX_HISTORY_LINES * _MIN_RECORD_BYTES:
        return None
    lines = history_file.read_text(encoding="utf-8").splitlines()
    if len(lines) + 1 <= MAX_HISTORY_LINES:
        return None
    return [*lines[-(TRIMMED_HISTORY_LINES - 1) :], new_line]


def _append_history(history_file: Path, record: dict[str, Any]) -> bool:
    """Append ``record`` unless it repeats the last line; trim past the bound.

    Only the file's tail is read for the duplicate check. A last line a crash left
    without its newline gets one first, so the new record is a line of its own. Past
    ``MAX_HISTORY_LINES`` the file is atomically rewritten down to
    ``TRIMMED_HISTORY_LINES``. False when the disk refused; the failure is logged and
    never raised.
    """
    try:
        tail, size = _read_tail(history_file)
        if _repeats_last_line(tail, record, history_file):
            return True
        new_line = json.dumps(record)
        history_file.parent.mkdir(parents=True, exist_ok=True)
        kept = _trimmed_lines(history_file, size, new_line) if size else None
        if kept is not None:
            tmp_path = unique_temp_path(history_file)
            try:
                tmp_path.write_text("\n".join(kept) + "\n", encoding="utf-8")
                tmp_path.replace(history_file)
            except OSError:
                _discard_temp_file(tmp_path)
                raise
        else:
            lead = "\n" if tail and not tail.endswith(b"\n") else ""
            with history_file.open("a", encoding="utf-8") as handle:
                handle.write(lead + new_line + "\n")
    except OSError as exc:
        return _history_failed(history_file, exc)
    return True


def _history_failed(history_file: Path, exc: OSError) -> bool:
    log_and_continue(
        logger,
        exc,
        reason=(
            f"Could not append to usage history {history_file}; the history is optional "
            "and the snapshot file and memory copy are unaffected"
        ),
    )
    return False


def usage_state_file(daemon_untracked_dir: Path) -> Path:
    """The host-wide snapshot file inside the daemon's untracked directory."""
    return daemon_untracked_dir / STATE_FILE_NAME


def usage_history_file(state_file: Path) -> Path:
    """The usage history file, beside the snapshot file."""
    return state_file.parent / HISTORY_FILE_NAME


def resolve_usage_state_file() -> Path | None:
    """The snapshot file for the running project, or None before ProjectContext exists."""
    from claude_code_hooks_daemon.core.project_context import ProjectContext

    if not ProjectContext.is_initialized():
        logger.debug("No project context; usage snapshot is memory-only")
        return None
    return usage_state_file(ProjectContext.daemon_untracked_dir())


def resolve_usage_history_file() -> Path | None:
    """The usage history file for the running project, or None before ProjectContext exists."""
    state_file = resolve_usage_state_file()
    return None if state_file is None else usage_history_file(state_file)


class UsageTracker:
    """Holds the latest usage windows and mirrors them to a host-wide file."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._five_hour: UsageWindow | None = None
        self._seven_day: UsageWindow | None = None
        self._spend_limit: UsageWindow | None = None
        # (percentage, resets_at) pairs last handed to the persister, and when.
        self._persisted_key: tuple[tuple[float, int] | None, ...] | None = None
        self._persisted_at: float = 0.0

    def reset(self) -> None:
        """Forget everything held in memory. For tests and session cleanup."""
        with self._lock:
            self._five_hour = None
            self._seven_day = None
            self._spend_limit = None
            self._persisted_key = None
            self._persisted_at = 0.0

    def update_from_status_event(
        self,
        hook_input: dict[str, Any],
        *,
        now: float,
        state_file: Path | None = None,
    ) -> None:
        """Fold a Status event's ``rate_limits`` into the snapshot.

        Args:
            hook_input: Status event payload.
            now: Epoch seconds at which the event was observed.
            state_file: Host-wide file to mirror to, or None for memory only.
        """
        rate_limits = hook_input.get(RATE_LIMITS_KEY)
        if not isinstance(rate_limits, dict):
            return
        five = _parse_window(rate_limits.get(FIVE_HOUR_KEY), now)
        seven = _parse_window(rate_limits.get(SEVEN_DAY_KEY), now)
        spend = _parse_window(rate_limits.get(SPEND_LIMIT_KEY), now, may_exceed_max=True)
        if five is None and seven is None and spend is None:
            return
        with self._lock:
            if five is not None:
                self._five_hour = five
            if seven is not None:
                self._seven_day = seven
            if spend is not None:
                self._spend_limit = spend
            self._persist_locked(state_file, now)

    def _persist_locked(self, state_file: Path | None, now: float) -> None:
        """Write the file if the reading changed or the heartbeat elapsed. Never raises."""
        if state_file is None:
            return
        windows = (
            (SEVEN_DAY_KEY, self._seven_day),
            (FIVE_HOUR_KEY, self._five_hour),
            (SPEND_LIMIT_KEY, self._spend_limit),
        )
        key = tuple((w.used_percentage, w.resets_at) if w else None for _, w in windows)
        changed = key != self._persisted_key
        if not changed and now - self._persisted_at < PERSIST_HEARTBEAT_SECONDS:
            return
        # Recorded before the write, so a failing disk is retried once per
        # change or heartbeat rather than on every Status event.
        self._persisted_key = key
        self._persisted_at = now
        payload: dict[str, dict[str, float | int] | str] = {
            name: _window_to_json(window) for name, window in windows if window is not None
        }
        payload[_WRITER] = _writer_mark()
        _write_state_file(state_file, payload)
        if changed and (self._five_hour or self._seven_day):
            _append_history(
                usage_history_file(state_file),
                _history_record(self._five_hour, self._seven_day, now),
            )

    def latest(
        self, *, now: float, state_file: Path | None = None, any_writer: bool = False
    ) -> UsageSnapshot | None:
        """The live usage windows, or None when there are none.

        Memory is authoritative once any Status event has been seen. Until
        then the host-wide file, when given, supplies the last reading.

        Args:
            now: Epoch seconds the caller judges expiry against.
            state_file: Host-wide file to fall back to, or None for memory only.
            any_writer: Also take a file a daemon on another host wrote. For a report
                about the checkout; never for a decision about this daemon's sessions,
                which may be on another account (#1166).
        """
        with self._lock:
            five, seven, spend = self._five_hour, self._seven_day, self._spend_limit
        if five is None and seven is None and spend is None and state_file is not None:
            five, seven, spend = _read_file(state_file, any_writer=any_writer)
        five, seven, spend = _live(five, now), _live(seven, now), _live(spend, now)
        if five is None and seven is None and spend is None:
            return None
        return UsageSnapshot(five_hour=five, seven_day=seven, spend_limit=spend)
