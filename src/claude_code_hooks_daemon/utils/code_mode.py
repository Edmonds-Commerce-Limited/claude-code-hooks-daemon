"""Whether Code Mode is in play (Plan 00650 Task 5.3).

Code Mode is requested by ``CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1``, but the env
var is a REQUEST only: a resumed session can ignore it, so only the session
itself can confirm Code Mode, by offering the ``REPL`` tool. Reports therefore
carry two facts: "requested" from the environment, and when this project's
daemon last SAW a ``REPL`` PreToolUse, from the sighting record the daemon
keeps (see :mod:`claude_code_hooks_daemon.daemon.repl_sighting`).

``optimal_config_checker`` and the bug reporters both read the request through
:func:`code_mode_requested`, and the daemon and the reporters share the record
format through :func:`write_repl_sighting` and :func:`read_repl_sighting`.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue

logger = logging.getLogger(__name__)

CODE_MODE_ENV_VAR: Final[str] = "CLAUDE_CODE_EXPERIMENTAL_CODE_MODE"
_CODE_MODE_ON_VALUE: Final[str] = "1"

#: The one small file, in the daemon's untracked dir, overwritten in place.
REPL_SIGHTING_FILENAME: Final[str] = "repl-last-seen.json"
_SEEN_AT_KEY: Final[str] = "seen_at"
_SESSION_ID_KEY: Final[str] = "session_id"
#: Reports are published: a session id prefix identifies, the whole id is not needed.
_SESSION_PREFIX_LENGTH: Final[int] = 8
_SECONDS_PER_MINUTE: Final[int] = 60


@dataclass(frozen=True)
class ReplSighting:
    """The newest REPL PreToolUse this project's daemon saw."""

    seen_at: float
    session_id: str


def code_mode_requested(environ: Mapping[str, str] | None = None) -> bool:
    """Return True when the environment requests Code Mode.

    Args:
        environ: The environment to read; the process environment when None.

    Returns:
        True only when the env var is exactly "1", the value Claude Code reads
        as on.
    """
    env = os.environ if environ is None else environ
    return env.get(CODE_MODE_ENV_VAR, "") == _CODE_MODE_ON_VALUE


def write_repl_sighting(untracked_dir: Path, sighting: ReplSighting) -> None:
    """Overwrite the sighting record atomically.

    Args:
        untracked_dir: The daemon's untracked directory; created if missing.
        sighting: The sighting to record.

    Raises:
        OSError: When the directory or file cannot be written.
    """
    untracked_dir.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({_SEEN_AT_KEY: sighting.seen_at, _SESSION_ID_KEY: sighting.session_id})
    fd, tmp_name = tempfile.mkstemp(dir=untracked_dir, prefix=f".{REPL_SIGHTING_FILENAME}.")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        tmp_path.replace(untracked_dir / REPL_SIGHTING_FILENAME)
    except OSError:
        tmp_path.unlink(missing_ok=True)
        raise


def read_repl_sighting(untracked_dir: Path) -> ReplSighting | None:
    """Read the sighting record.

    Args:
        untracked_dir: The daemon's untracked directory.

    Returns:
        The sighting, or None when the daemon has recorded none.

    Raises:
        ValueError: When the record exists but is not a valid sighting.
        OSError: When the record exists but cannot be read.
    """
    path = untracked_dir / REPL_SIGHTING_FILENAME
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("REPL sighting record is not a JSON object")
    seen_at = data.get(_SEEN_AT_KEY)
    session_id = data.get(_SESSION_ID_KEY)
    if isinstance(seen_at, bool) or not isinstance(seen_at, int | float):
        raise ValueError("REPL sighting record has no numeric seen_at")
    if not isinstance(session_id, str):
        raise ValueError("REPL sighting record has no session_id string")
    return ReplSighting(seen_at=float(seen_at), session_id=session_id)


def code_mode_report_line(*, requested: bool, untracked_dir: Path, now: float) -> str:
    """The Code Mode facts a report carries, and nothing more.

    Reports are published, so the line names no path, no variable and no
    value: whether Code Mode was requested, and when the daemon last saw a
    REPL tool call, with the first characters of that session's id.

    Args:
        requested: Whether the environment requested Code Mode.
        untracked_dir: The daemon's untracked directory, holding the record.
        now: The current time, in epoch seconds.

    Returns:
        For example "requested (env); REPL tool last seen by this project's
        daemon 3 min ago (session 01234567)".
    """
    requested_text = "requested (env)" if requested else "not requested (env)"
    try:
        sighting = read_repl_sighting(untracked_dir)
    except (OSError, ValueError) as exc:
        # A record that cannot be read proves no sighting, so the report says
        # none was seen rather than inventing one; the cause goes to the log.
        log_and_continue(
            logger,
            exc,
            reason="an unreadable REPL sighting record is reported as no sighting",
        )
        sighting = None
    if sighting is None:
        return f"{requested_text}; no REPL tool call seen by the daemon since it started"
    minutes = max(0, int(now - sighting.seen_at) // _SECONDS_PER_MINUTE)
    session = sighting.session_id[:_SESSION_PREFIX_LENGTH] or "unknown"
    return (
        f"{requested_text}; REPL tool last seen by this project's daemon {minutes} min ago "
        f"(session {session})"
    )
