"""The merges a seat made itself, kept for its own later cleanup (Plan 00665 A1).

The post-merge hook records each merged branch here with no git network call. The
hygiene runner of the SAME session reads the record later and cleans those branches
without the periodic sweep's worktree grace. One small JSON file per session, replaced
atomically, bounded in size and age. Only the recording session's own, fresh,
well-formed entries are honoured; anything else reads as nothing.
"""

from __future__ import annotations

import fcntl
import json
import logging
import time
from collections.abc import Collection, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.handlers.status_line.thread_registry import safe_session_stem
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.temp_names import unique_temp_path

logger = logging.getLogger(__name__)

__all__ = [
    "MAX_AGE_SECONDS",
    "MAX_ENTRIES",
    "OwnedMerge",
    "drop_owned",
    "read_owned",
    "record_merges",
]

#: Directory under the daemon's untracked state that holds one file per session.
RECORD_DIR: Final[str] = "branch-owner-merges"

#: An entry older than this is ignored and dropped on the next write.
MAX_AGE_SECONDS: Final[float] = 24 * 3600.0

#: The newest entries kept per session.
MAX_ENTRIES: Final[int] = 50

_KEY: Final[str] = "merges"

#: The one lock file of the record directory (never removed, so all holders share an inode).
LOCK_NAME: Final[str] = ".lock"

#: Longest the hook path waits for the lock, and the pause between tries.
LOCK_WAIT_SECONDS: Final[float] = 0.3
LOCK_POLL_SECONDS: Final[float] = 0.02


@dataclass(frozen=True)
class OwnedMerge:
    """One branch this session merged: its name, the target, the merged tip, and when."""

    name: str
    target: str
    tip: str
    session_id: str
    recorded_at: float


def _path(untracked: Path, session_id: str) -> Path:
    return untracked / RECORD_DIR / f"{safe_session_stem(session_id)}.json"


def _parse(raw: object) -> OwnedMerge | None:
    if not isinstance(raw, dict):
        return None
    name, target, tip, owner, at = (
        raw.get("name"),
        raw.get("target"),
        raw.get("tip"),
        raw.get("session_id"),
        raw.get("recorded_at"),
    )
    if not (
        isinstance(name, str)
        and isinstance(target, str)
        and isinstance(tip, str)
        and isinstance(owner, str)
        and isinstance(at, int | float)
        and not isinstance(at, bool)
    ):
        return None
    return OwnedMerge(name=name, target=target, tip=tip, session_id=owner, recorded_at=float(at))


def _load(untracked: Path, session_id: str) -> list[OwnedMerge]:
    """This session's entries as stored; unreadable or malformed reads as none."""
    path = _path(untracked, session_id)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        log_and_continue(
            logger,
            exc,
            reason="owner merge record unreadable; no branch is cleaned as owned",
            level=logging.WARNING,
        )
        return []
    items = payload.get(_KEY) if isinstance(payload, dict) else None
    if not isinstance(items, list):
        return []
    parsed = [_parse(item) for item in items]
    if any(entry is None for entry in parsed):
        return []
    return [e for e in parsed if e is not None and e.session_id == session_id]


def _store(untracked: Path, session_id: str, merges: Sequence[OwnedMerge]) -> None:
    path = _path(untracked, session_id)
    if not merges:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    kept = sorted(merges, key=lambda m: m.recorded_at)[-MAX_ENTRIES:]
    tmp = unique_temp_path(path)
    tmp.write_text(json.dumps({_KEY: [asdict(m) for m in kept]}), encoding="utf-8")
    tmp.replace(path)


@contextmanager
def _locked(untracked: Path) -> Iterator[bool]:
    """Serialise the read-modify-write (the hook and the runner can overlap); True when held.

    One ``flock`` on a single shared lock file for the whole record directory, so no
    per-session lock file is left behind. The wait is bounded (``LOCK_NB`` with a short
    retry, well under a second): the hook path must never stall. A timeout yields False
    and the caller skips its write; that is safe, since the periodic sweep, with its
    grace, still cleans the branch and an entry that was not dropped is retried later.
    """
    directory = untracked / RECORD_DIR
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / LOCK_NAME).open("a") as handle:
        deadline = time.monotonic() + LOCK_WAIT_SECONDS
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    logger.warning(
                        "owner merge record busy for %.2fs; this write is skipped and the "
                        "periodic sweep cleans the branch with its grace",
                        LOCK_WAIT_SECONDS,
                    )
                    yield False
                    return
                time.sleep(LOCK_POLL_SECONDS)
        yield True


def record_merges(untracked: Path, session_id: str, merges: Sequence[OwnedMerge]) -> None:
    """Add ``merges`` to this session's record (a name recorded again is replaced).

    Nothing is written when the lock cannot be taken within its short bound.
    """
    with _locked(untracked) as held:
        if not held:
            return
        by_name = {m.name: m for m in _load(untracked, session_id)}
        by_name.update({m.name: m for m in merges})
        _store(untracked, session_id, list(by_name.values()))


def read_owned(untracked: Path, session_id: str, *, now: float) -> tuple[OwnedMerge, ...]:
    """This session's fresh entries; another session's, stale and malformed ones are not."""
    return tuple(m for m in _load(untracked, session_id) if now - m.recorded_at <= MAX_AGE_SECONDS)


def drop_owned(untracked: Path, session_id: str, names: Collection[str]) -> None:
    """Forget the entries named ``names``."""
    with _locked(untracked) as held:
        if not held:
            return
        remaining = [m for m in _load(untracked, session_id) if m.name not in names]
        _store(untracked, session_id, remaining)
