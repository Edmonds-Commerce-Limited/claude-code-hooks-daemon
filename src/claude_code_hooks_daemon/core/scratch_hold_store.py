"""The scratch hold store: move an entry aside, put it back, list what is held (GitHub #1060).

A held entry is moved, never copied and never deleted, into ``<store>/<id>/content`` beside a
``record.json``. The store has three verbs, :meth:`HoldStore.hold`, :meth:`HoldStore.restore`
and :meth:`HoldStore.list`, and NO delete path: nothing in this module removes held content.

Rules every hold obeys:

* the entry is judged with ``lstat`` only; a link is moved as a link and never followed, and an
  entry that is itself a link is refused;
* the store and the entry share one filesystem (``st_dev``), and so does every node inside; the
  move is one ``rename``, so a cross-device move is refused with nothing moved;
* the entry is inventoried before and after the move; a tree that differs is put back;
* two hard limits, held ids and held bytes: at either, a hold is refused as "store full".

Every refusal appends a ``scratch-hold-refused`` event and raises :class:`HoldRefused`.
"""

from __future__ import annotations

import errno
import fcntl
import hashlib
import json
import logging
import os
import re
import secrets
import stat
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.core.scratch_deletion import append_event
from claude_code_hooks_daemon.core.scratch_fs_ops import (
    ClaimRefused,
    check_name,
    rename_noreplace_between,
)
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue

_LOG = logging.getLogger(__name__)

#: The directory inside a hold id that receives the moved entry.
CONTENT_NAME: Final[str] = "content"
#: The file inside a hold id that describes it.
RECORD_NAME: Final[str] = "record.json"
_LOCK_NAME: Final[str] = ".lock"
_ID_SHAPE: Final[re.Pattern[str]] = re.compile(r"^h-[A-Za-z0-9-]+$")
_OPEN_DIR: Final[int] = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_RESTORABLE: Final[frozenset[str]] = frozenset({"held", "contested"})
STATE_MOVING: Final[str] = "moving"
STATE_HELD: Final[str] = "held"
STATE_CONTESTED: Final[str] = "contested"
STATE_RESTORED: Final[str] = "restored"
#: What a refusal at either limit starts with.
STORE_FULL: Final[str] = "store full"

#: ``(relative path, mode, size, mtime_ns, inode)`` of one node.
_Row = tuple[str, int, int, int, int]


class HoldRefused(Exception):
    """A hold or restore did not happen; nothing was lost."""


@dataclass(frozen=True)
class HoldLimits:
    """The two hard limits of the store."""

    max_ids: int
    max_bytes: int


@dataclass(frozen=True)
class HeldRecord:
    """One entry in the store."""

    hold_id: str
    entry_name: str
    origin_dir: str
    held_at: float
    bytes: int
    nodes: int
    state: str


@dataclass(frozen=True)
class HoldListing:
    """What the store holds: the count, the bytes, the oldest hold and the limits."""

    count: int
    bytes: int
    oldest_held_at: float | None
    limits: HoldLimits
    records: tuple[HeldRecord, ...]
    #: Ids whose record could not be read; they still count against the id limit.
    torn: tuple[str, ...] = field(default=())


@dataclass(frozen=True)
class Restored:
    """Where a restored entry now is, and whether its tree differs from the one held."""

    path: Path
    changed: bool


def _device_of(path: Path) -> int:
    """The ``st_dev`` of ``path`` (not following a link)."""
    return os.lstat(path).st_dev


def _inventory(root: Path) -> tuple[list[_Row], int, int]:
    """``(rows, bytes, nodes on another device)`` of the tree at ``root``; no link is followed.

    The change time is left out of a row: a rename moves it.
    """
    top = os.lstat(root)
    rows: list[_Row] = [(".", top.st_mode, top.st_size, top.st_mtime_ns, top.st_ino)]
    total = 0 if stat.S_ISDIR(top.st_mode) else top.st_size
    foreign = 0
    pending: list[tuple[Path, str]] = [(root, "")] if stat.S_ISDIR(top.st_mode) else []
    while pending:
        directory, prefix = pending.pop()
        with os.scandir(directory) as listing:
            children = sorted(listing, key=lambda each: each.name)
        for child in children:
            info = child.stat(follow_symlinks=False)
            rel = f"{prefix}{child.name}"
            rows.append((rel, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ino))
            foreign += info.st_dev != top.st_dev
            if stat.S_ISDIR(info.st_mode):
                pending.append((Path(child.path), f"{rel}/"))
            else:
                total += info.st_size
    rows.sort()
    return rows, total, foreign


def _digest(rows: Sequence[_Row]) -> str:
    text = "".join(f"{row[0]}\0{row[1]}\0{row[2]}\0{row[3]}\0{row[4]}\n" for row in rows)
    return hashlib.sha256(text.encode("utf-8", errors="surrogateescape")).hexdigest()


def _rename_between(src_dir: Path, src: str, dst_dir: Path, dst: str) -> None:
    """Rename ``src_dir/src`` to ``dst_dir/dst`` without replacing; no link is followed."""
    src_fd = os.open(src_dir, _OPEN_DIR)
    try:
        dst_fd = os.open(dst_dir, _OPEN_DIR)
        try:
            rename_noreplace_between(src_fd, src, dst_fd, dst)
        finally:
            os.close(dst_fd)
    finally:
        os.close(src_fd)


class HoldStore:
    """The hold store at ``path``, bounded by ``limits``; events go to ``events_path``."""

    def __init__(self, path: Path, limits: HoldLimits, *, events_path: Path | None = None) -> None:
        self._path = path
        self._limits = limits
        self._events = events_path

    @property
    def path(self) -> Path:
        """The store directory."""
        return self._path

    @property
    def limits(self) -> HoldLimits:
        """The two hard limits."""
        return self._limits

    def _emit(self, event: dict[str, object]) -> None:
        if self._events is not None:
            append_event(self._events, event)

    def _refuse(self, name: str, origin_dir: Path, reason: str, now: float) -> HoldRefused:
        self._emit(
            {
                "event": "scratch-hold-refused",
                "name": name,
                "origin_dir": str(origin_dir),
                "reason": reason,
                "at": now,
            }
        )
        return HoldRefused(reason)

    def _ensure_store(self) -> None:
        if self._path.is_symlink():
            raise HoldRefused(f"the hold store {self._path} is a link")
        self._path.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._path.chmod(0o700)

    def _lock(self) -> int:
        fd = os.open(self._path / _LOCK_NAME, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        return fd

    def _write_record(self, hold_id: str, record: Mapping[str, object]) -> None:
        directory = self._path / hold_id
        temp = directory / f"{RECORD_NAME}.tmp"
        temp.write_text(json.dumps(record, sort_keys=True), encoding="utf-8")
        temp.replace(directory / RECORD_NAME)

    def _read_record(self, hold_id: str) -> dict[str, object]:
        try:
            loaded = json.loads((self._path / hold_id / RECORD_NAME).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise HoldRefused(f"the record of {hold_id} is unreadable: {exc}") from exc
        if not isinstance(loaded, dict) or "state" not in loaded:
            raise HoldRefused(f"the record of {hold_id} is not a hold record")
        return loaded

    def list(self) -> HoldListing:
        """Every hold in the store: count, bytes, the oldest hold and the limits."""
        records: list[HeldRecord] = []
        torn: list[str] = []
        if self._path.is_dir() and not self._path.is_symlink():
            for child in sorted(self._path.iterdir()):
                if not _ID_SHAPE.match(child.name):
                    continue
                try:
                    data = self._read_record(child.name)
                    if data["state"] == STATE_RESTORED:
                        continue
                    records.append(
                        HeldRecord(
                            hold_id=child.name,
                            entry_name=str(data["entry_name"]),
                            origin_dir=str(data["origin_dir"]),
                            held_at=float(str(data["held_at"])),
                            bytes=int(str(data["bytes"])),
                            nodes=int(str(data["nodes"])),
                            state=str(data["state"]),
                        )
                    )
                except (HoldRefused, KeyError, ValueError) as exc:
                    log_and_continue(
                        _LOG, exc, reason=f"hold store: {child.name} has no usable record"
                    )
                    torn.append(child.name)
        return HoldListing(
            count=len(records) + len(torn),
            bytes=sum(each.bytes for each in records),
            oldest_held_at=min((each.held_at for each in records), default=None),
            limits=self._limits,
            records=tuple(records),
            torn=tuple(torn),
        )

    def hold(
        self,
        origin_dir: Path,
        name: str,
        *,
        now: float,
        origin: Mapping[str, str] | None = None,
        before_move: Callable[[], str] | None = None,
    ) -> HeldRecord:
        """Move entry ``name`` of ``origin_dir`` into the store.

        ``before_move`` is asked once, under the store lock and just before the rename; a
        non-empty answer is the reason to refuse.

        Raises:
            HoldRefused: The entry is missing, a link, on another filesystem, would pass a
                limit ("store full"), or changed while it moved. It is then where it was.
        """
        try:
            check_name(name)
        except ValueError as exc:
            raise self._refuse(name, origin_dir, f"not a plain entry name: {name!r}", now) from exc
        source = origin_dir / name
        try:
            info = os.lstat(source)
        except FileNotFoundError as exc:
            raise self._refuse(name, origin_dir, f"entry not found: {source}", now) from exc
        if stat.S_ISLNK(info.st_mode):
            raise self._refuse(name, origin_dir, f"{source} is a link, never held", now)
        try:
            self._ensure_store()
        except HoldRefused as exc:
            raise self._refuse(name, origin_dir, str(exc), now) from exc
        try:
            if _device_of(self._path) != _device_of(source):
                raise self._refuse(name, origin_dir, "the store is on another filesystem", now)
            before, size, foreign = _inventory(source)
        except OSError as exc:
            raise self._refuse(
                name, origin_dir, f"the entry changed or vanished while read: {exc}", now
            ) from exc
        if foreign:
            raise self._refuse(name, origin_dir, "holds a path on another filesystem", now)
        lock = self._lock()
        try:
            return self._hold_locked(
                source, origin_dir, name, before, size, now, origin or {}, before_move
            )
        finally:
            os.close(lock)

    def _hold_locked(
        self,
        source: Path,
        origin_dir: Path,
        name: str,
        before: Sequence[_Row],
        size: int,
        now: float,
        origin: Mapping[str, str],
        before_move: Callable[[], str] | None,
    ) -> HeldRecord:
        current = self.list()
        if current.count >= self._limits.max_ids:
            raise self._refuse(
                name,
                origin_dir,
                f"{STORE_FULL}: {current.count} ids held, limit is {self._limits.max_ids}",
                now,
            )
        if current.bytes + size > self._limits.max_bytes:
            raise self._refuse(
                name,
                origin_dir,
                f"{STORE_FULL}: {current.bytes} + {size} bytes would pass the limit of "
                f"{self._limits.max_bytes}",
                now,
            )
        try:
            refusal = before_move() if before_move is not None else ""
        except OSError as exc:
            refusal = f"the entry changed or vanished while it was judged: {exc}"
        if refusal:
            raise self._refuse(name, origin_dir, refusal, now)
        stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(now))
        hold_id = f"h-{stamp}-{secrets.token_hex(8)}"
        directory = self._path / hold_id
        try:
            directory.mkdir(mode=0o700)
        except OSError as exc:
            raise self._refuse(name, origin_dir, f"the hold directory failed: {exc}", now) from exc
        record: dict[str, object] = {
            "schema": 1,
            "id": hold_id,
            "state": STATE_MOVING,
            "entry_name": name,
            "origin_dir": str(origin_dir),
            "held_at": now,
            "bytes": size,
            "nodes": len(before),
            "inventory_sha256": _digest(before),
            "origin": dict(origin),
        }
        try:
            self._write_record(hold_id, record)
        except OSError as exc:
            self._abandon(directory)
            raise self._refuse(name, origin_dir, f"the hold record failed: {exc}", now) from exc
        content = directory / CONTENT_NAME
        try:
            source.rename(content)
        except OSError as exc:
            self._abandon(directory)
            why = (
                "cross-device move refused (another filesystem)"
                if exc.errno == errno.EXDEV
                else f"the move failed: {exc}"
            )
            raise self._refuse(name, origin_dir, why, now) from exc
        try:
            after, _size, _foreign = _inventory(content)
        except OSError as exc:
            raise self._put_back(
                directory, origin_dir, name, record, now, f"a node was unreadable ({exc})"
            ) from exc
        if after != before:
            raise self._put_back(directory, origin_dir, name, record, now, "it differs")
        record["state"] = STATE_HELD
        self._write_record(hold_id, record)
        self._emit(
            {
                "event": "scratch-hold",
                "id": hold_id,
                "name": name,
                "origin_dir": str(origin_dir),
                "nodes": len(before),
                "bytes": size,
                "inventory_sha256": record["inventory_sha256"],
                "at": now,
            }
        )
        return HeldRecord(hold_id, name, str(origin_dir), now, size, len(before), STATE_HELD)

    def _abandon(self, directory: Path) -> None:
        """Drop the scaffolding of a hold that moved nothing: a record and an empty directory."""
        (directory / RECORD_NAME).unlink(missing_ok=True)
        directory.rmdir()

    def _put_back(
        self,
        directory: Path,
        origin_dir: Path,
        name: str,
        record: dict[str, object],
        now: float,
        why: str,
    ) -> HoldRefused:
        """Rename a tree that changed in the move back; if its name is taken, it stays held."""
        try:
            _rename_between(directory, CONTENT_NAME, origin_dir, name)
        except (OSError, ClaimRefused) as exc:
            record["state"] = STATE_CONTESTED
            self._write_record(directory.name, record)
            return self._refuse(
                name,
                origin_dir,
                f"the tree changed during the move ({why}) and could not be put back ({exc}); "
                f"it stays held as {directory.name} (contested)",
                now,
            )
        self._abandon(directory)
        return self._refuse(
            name, origin_dir, f"the tree changed during the move ({why}); put back", now
        )

    def restore(self, hold_id: str, *, to: Path | None = None) -> Restored:
        """Move a held entry back, to its origin directory or to ``to``; never replaces.

        A tree that changed while held restores all the same; ``changed`` says so.

        Raises:
            HoldRefused: Unknown id, a record that is not usable, a state that is not
                restorable, a missing destination directory or a destination already present.
        """
        if not _ID_SHAPE.match(hold_id):
            raise HoldRefused(f"not a hold id: {hold_id!r}")
        if not (self._path / hold_id).is_dir():
            raise HoldRefused(f"unknown hold id: {hold_id}")
        record = self._read_record(hold_id)
        if record["state"] not in _RESTORABLE:
            raise HoldRefused(f"{hold_id} is {record['state']}, not restorable")
        name = check_name(str(record["entry_name"]))
        destination_dir = to if to is not None else Path(str(record["origin_dir"]))
        label = "origin directory" if to is None else "destination directory"
        if destination_dir.is_symlink() or not destination_dir.is_dir():
            raise HoldRefused(f"the {label} {destination_dir} is missing")
        destination = destination_dir / name
        if os.path.lexists(destination):
            raise HoldRefused(f"the destination exists: {destination}")
        content = self._path / hold_id / CONTENT_NAME
        rows, _size, _foreign = _inventory(content)
        changed = _digest(rows) != record.get("inventory_sha256")
        lock = self._lock()
        try:
            try:
                _rename_between(content.parent, CONTENT_NAME, destination_dir, name)
            except FileExistsError as exc:
                raise HoldRefused(f"the destination exists: {destination}") from exc
            except (OSError, ClaimRefused) as exc:
                raise HoldRefused(f"restore refused: {exc}") from exc
            record["state"] = STATE_RESTORED
            record["restored_to"] = str(destination)
            self._write_record(hold_id, record)
        finally:
            os.close(lock)
        self._emit(
            {
                "event": "scratch-held-restore",
                "id": hold_id,
                "destination": str(destination),
                "changed": changed,
                "at": time.time(),
            }
        )
        return Restored(destination, changed)


def hold_status_lines(listing: HoldListing) -> list[str]:
    """The one status line of the store: held ids and bytes against the limits, the oldest hold."""
    oldest = (
        "none"
        if listing.oldest_held_at is None
        else time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(listing.oldest_held_at))
    )
    return [
        f"Held scratch: {listing.count} of {listing.limits.max_ids} ids, "
        f"{listing.bytes} of {listing.limits.max_bytes} bytes; oldest held: {oldest}"
    ]


__all__ = [
    "CONTENT_NAME",
    "RECORD_NAME",
    "STORE_FULL",
    "HeldRecord",
    "HoldLimits",
    "HoldListing",
    "HoldRefused",
    "HoldStore",
    "Restored",
    "hold_status_lines",
]
