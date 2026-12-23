"""The hold store drains: held content expires after ``hold_ttl_days`` (Plan 00665 Task 3.2a).

Design section 6: nothing expires held content today, so a full store would become the new
"keeps everything". ``HoldStore.expire(now=, ttl_days=, device_of_fn=)`` deletes an entry
older than the TTL, one filesystem only, and emits ``scratch-hold-expired`` naming it.
``device_of_fn`` is the seam for ``st_dev``: a mount point is not made in a unit test.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.scratch_hold_store import (
    CONTENT_NAME,
    HoldLimits,
    HoldStore,
)

NOW = 1_800_000_000.0
DAY = 86400.0


@pytest.fixture
def scratch(tmp_path: Path) -> Path:
    path = tmp_path / "scratch"
    path.mkdir()
    return path


@pytest.fixture
def events(tmp_path: Path) -> Path:
    return tmp_path / "events.jsonl"


@pytest.fixture
def store(tmp_path: Path, events: Path) -> HoldStore:
    return HoldStore(tmp_path / "held", HoldLimits(2000, 2 * 1024**3), events_path=events)


def _entry(scratch: Path, name: str, *files: str) -> None:
    (scratch / name).mkdir()
    for each in files:
        target = scratch / name / each
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("x\n", encoding="utf-8")


def _real_device(path: Path) -> int:
    return os.lstat(path).st_dev


def test_an_entry_past_the_ttl_is_deleted_and_named_in_an_event(
    store: HoldStore, scratch: Path, events: Path
) -> None:
    _entry(scratch, "old", "a.txt")
    old = store.hold(scratch, "old", now=NOW).hold_id

    expired = store.expire(now=NOW + 15 * DAY, ttl_days=14, device_of_fn=_real_device)

    assert expired == (old,)
    assert store.list().records == ()
    assert not (store.path / old).exists()
    assert "scratch-hold-expired" in events.read_text(encoding="utf-8")
    assert old in events.read_text(encoding="utf-8")


def test_an_entry_inside_the_ttl_is_kept(store: HoldStore, scratch: Path) -> None:
    _entry(scratch, "young", "a.txt")
    young = store.hold(scratch, "young", now=NOW).hold_id

    expired = store.expire(now=NOW + 13 * DAY, ttl_days=14, device_of_fn=_real_device)

    assert expired == ()
    assert [record.hold_id for record in store.list().records] == [young]


def test_an_expired_entry_with_a_mount_below_it_is_deleted_one_filesystem_only(
    store: HoldStore, scratch: Path, events: Path
) -> None:
    _entry(scratch, "mixed", "plain.txt", "mnt/precious.txt")
    held_id = store.hold(scratch, "mixed", now=NOW).hold_id
    content = store.path / held_id / CONTENT_NAME

    def device_of(path: Path) -> int:
        return 4242 if path.name == "mnt" else _real_device(path)

    store.expire(now=NOW + 15 * DAY, ttl_days=14, device_of_fn=device_of)

    assert not (content / "plain.txt").exists()
    assert (content / "mnt" / "precious.txt").read_text(encoding="utf-8") == "x\n"
    assert "scratch-hold-expired" in events.read_text(encoding="utf-8")
