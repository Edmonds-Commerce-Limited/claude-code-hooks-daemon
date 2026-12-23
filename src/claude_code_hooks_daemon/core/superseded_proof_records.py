"""The holder checks a superseded proof saves between runs (Plan 00671, GitHub #1039).

One record is the answer to one question: which of branch B's commits does holder H, at
tip T, carry? It is keyed by the proof's context (algorithm, git version, scope, admission
config), the branch tip, the holder and its tip, so a moved tip or holder, a scope switch
or a changed rule misses it.

THE INVARIANT: a record may save time or cause a refusal. It may never by itself allow a
delete. This module only stores and returns facts; :func:`branch_delete_decision._search_holders`
re-runs live every holder a proof could rest on, so a stale, corrupt or forged record can
cost re-work or keep a branch, never lose one. A file that is torn, unparsable or of an
unknown version reads as empty.

The file lives at ``untracked/branch-inventory/superseded-proofs.json``: gitignored, per
repository, and safe to delete. It is written atomically (a temporary file, then a rename)
under a lock, and merged with what another process wrote meanwhile.
"""

from __future__ import annotations

import fcntl
import json
import logging
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.temp_names import unique_temp_path

logger = logging.getLogger(__name__)

RECORDS_RELATIVE_PATH: Final[Path] = Path("untracked/branch-inventory/superseded-proofs.json")
_FILE_VERSION: Final[int] = 1


@dataclass(frozen=True)
class HolderRecord:
    """What one holder check covered.

    ``considered`` is every commit the check looked at (the branch's unique commits and
    merges at the time); ``covered`` is the part the holder carried. The record can stand
    in for a live check only when the live commits are all in ``considered``, and then
    only to skip a holder that covered nothing.
    """

    considered: frozenset[str] | set[str]
    covered: frozenset[str] | set[str]


def _commit_set(value: Any) -> frozenset[str] | None:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        return None
    return frozenset(value)


def _read_entries(path: Path) -> dict[str, dict[str, Any]]:
    """The well-formed entries on disk; empty for a missing, torn or unknown-version file."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        log_and_continue(
            logger,
            exc,
            reason="an unreadable proof record file reads as empty; it only saves time",
            level=logging.WARNING,
        )
        return {}
    if not isinstance(data, dict) or data.get("version") != _FILE_VERSION:
        return {}
    entries = data.get("entries")
    if not isinstance(entries, dict):
        return {}
    return {
        key: entry
        for key, entry in entries.items()
        if isinstance(key, str) and isinstance(entry, dict) and isinstance(entry.get("tip"), str)
    }


class ProofRecords:
    """The records of one proof context: read once, added to in memory, flushed to disk."""

    def __init__(self, path: Path, context: str, disk: Mapping[str, dict[str, Any]]) -> None:
        self._path = path
        self._context = context
        self._disk = dict(disk)
        self._added: dict[str, dict[str, Any]] = {}

    @classmethod
    def load(cls, path: Path, context: str) -> ProofRecords:
        """The records at ``path`` for ``context``; an unreadable file is empty."""
        return cls(path, context, _read_entries(path))

    def _key(self, tip: str, holder: str, holder_tip: str) -> str:
        return f"{self._context}:{tip}:{holder}:{holder_tip}"

    def get(self, tip: str, holder: str, holder_tip: str) -> HolderRecord | None:
        """The record for this branch tip against this holder at this tip, or None."""
        key = self._key(tip, holder, holder_tip)
        entry = self._added.get(key) or self._disk.get(key)
        if entry is None:
            return None
        considered, covered = _commit_set(entry.get("considered")), _commit_set(
            entry.get("covered")
        )
        if considered is None or covered is None:
            return None
        return HolderRecord(considered=considered, covered=covered)

    def put(self, tip: str, holder: str, holder_tip: str, record: HolderRecord) -> None:
        """Remember a completed holder check (written by :meth:`flush`)."""
        self._added[self._key(tip, holder, holder_tip)] = {
            "tip": tip,
            "considered": sorted(record.considered),
            "covered": sorted(record.covered),
        }

    def progress(self, tip: str) -> int:
        """How many holder checks of this context are recorded for the branch tip."""
        prefix = f"{self._context}:{tip}:"
        keys = {key for key in (*self._disk, *self._added) if key.startswith(prefix)}
        return len(keys)

    @property
    def dirty(self) -> bool:
        """Whether holder checks were put since the last flush."""
        return bool(self._added)

    def flush(self, *, live_tips: Collection[str]) -> None:
        """Merge the added records into the file, keeping only entries of live branch tips.

        Taken under a lock and written atomically; a failure costs the next run time, not
        correctness, so it is logged and the run goes on.
        """
        if not self._added:
            return
        live = set(live_tips)
        lock_path = self._path.with_name(self._path.name + ".lock")
        scratch = unique_temp_path(self._path)
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with lock_path.open("a", encoding="utf-8") as lock:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
                merged = {**_read_entries(self._path), **self._added}
                kept = {key: entry for key, entry in merged.items() if entry["tip"] in live}
                document = {"version": _FILE_VERSION, "entries": kept}
                scratch.write_text(json.dumps(document, sort_keys=True), encoding="utf-8")
                scratch.replace(self._path)
        except OSError as exc:
            log_and_continue(
                logger,
                exc,
                reason="an unwritable proof record file costs the next run time, not correctness",
                level=logging.WARNING,
            )
            return
        self._disk.update(self._added)
        self._added.clear()
