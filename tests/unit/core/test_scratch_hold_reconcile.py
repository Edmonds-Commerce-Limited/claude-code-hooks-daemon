"""Crash durability of the hold store: fsync order and reconcile (GitHub #1060, S1, item B).

A crash can stop a hold or a restore between its steps. Every record is reconciled under the
store lock, on ``list`` and on ``hold``, from what is actually on disk; no branch deletes
content.
"""

from __future__ import annotations

import errno
import json
import os
from collections.abc import Callable
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import scratch_hold_store
from claude_code_hooks_daemon.core.scratch_hold_store import (
    HeldRecord,
    HoldLimits,
    HoldRefused,
    HoldStore,
)

NOW = 1_800_000_000.0


@pytest.fixture
def scratch(tmp_path: Path) -> Path:
    root = tmp_path / "main" / "untracked" / "scratch"
    root.mkdir(parents=True)
    return root


@pytest.fixture
def store(tmp_path: Path) -> HoldStore:
    return HoldStore(tmp_path / "main" / "untracked" / "scratch-held", HoldLimits(10, 10**6))


def _entry(scratch: Path, name: str = "note") -> Path:
    entry = scratch / name
    entry.mkdir()
    (entry / "a.txt").write_text("hello")
    return entry


def _record_path(store: HoldStore, hold_id: str) -> Path:
    return store.path / hold_id / "record.json"


def _read(store: HoldStore, hold_id: str) -> dict[str, object]:
    loaded: dict[str, object] = json.loads(_record_path(store, hold_id).read_text())
    return loaded


def _patch(store: HoldStore, hold_id: str, **fields: object) -> None:
    data = _read(store, hold_id)
    data.update(fields)
    _record_path(store, hold_id).write_text(json.dumps(data))


def _held(store: HoldStore, scratch: Path) -> HeldRecord:
    _entry(scratch)
    return store.hold(scratch, "note", now=NOW)


def _give_back(store: HoldStore, record: HeldRecord, scratch: Path) -> None:
    """Put the content back at the origin: the rename never happened."""
    (store.path / record.hold_id / "content").rename(scratch / record.entry_name)


def _reconcile_via_list(store: HoldStore, scratch: Path) -> None:
    store.list()


def _reconcile_via_hold(store: HoldStore, scratch: Path) -> None:
    _entry(scratch, "other")
    store.hold(scratch, "other", now=NOW)


VIA = pytest.mark.parametrize(
    "reconcile", [_reconcile_via_list, _reconcile_via_hold], ids=["list", "hold"]
)
Reconcile = Callable[[HoldStore, Path], None]


class TestRecordDurability:
    def _watch(self, monkeypatch: pytest.MonkeyPatch) -> list[str]:
        events: list[str] = []
        real_fsync = os.fsync
        real_replace = os.replace

        def fsync(fd: int) -> None:
            events.append(f"fsync {Path(f'/proc/self/fd/{fd}').readlink()}")
            real_fsync(fd)

        def replace(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
            events.append(f"replace {dst}")
            real_replace(src, dst)

        monkeypatch.setattr(os, "fsync", fsync)
        monkeypatch.setattr(os, "replace", replace)
        return events

    def test_the_temp_file_is_synced_before_the_replace_and_the_id_directory_after(
        self, store: HoldStore, scratch: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        events = self._watch(monkeypatch)
        record = _held(store, scratch)
        directory = str(store.path / record.hold_id)
        replace = events.index(f"replace {directory}/record.json")
        assert f"fsync {directory}/record.json.tmp" in events[:replace]
        assert f"fsync {directory}" in events[replace:]

    def test_the_store_directory_is_synced_after_it_is_created(
        self, store: HoldStore, scratch: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        events = self._watch(monkeypatch)
        _held(store, scratch)
        assert f"fsync {store.path}" in events


class TestReconcile:
    @VIA
    def test_moving_with_content_becomes_held(
        self, store: HoldStore, scratch: Path, reconcile: Reconcile
    ) -> None:
        record = _held(store, scratch)
        _patch(store, record.hold_id, state="moving")
        reconcile(store, scratch)
        assert _read(store, record.hold_id)["state"] == "held"
        assert (store.path / record.hold_id / "content" / "a.txt").read_text() == "hello"

    @VIA
    def test_moving_with_no_content_drops_only_the_scaffolding(
        self, store: HoldStore, scratch: Path, reconcile: Reconcile
    ) -> None:
        record = _held(store, scratch)
        _give_back(store, record, scratch)
        _patch(store, record.hold_id, state="moving")
        reconcile(store, scratch)
        assert not (store.path / record.hold_id).exists()
        assert (scratch / "note" / "a.txt").read_text() == "hello"

    @VIA
    def test_moving_with_content_and_the_origin_name_taken_is_contested(
        self, store: HoldStore, scratch: Path, reconcile: Reconcile
    ) -> None:
        record = _held(store, scratch)
        _patch(store, record.hold_id, state="moving")
        _entry(scratch)
        reconcile(store, scratch)
        assert _read(store, record.hold_id)["state"] == "contested"
        assert (store.path / record.hold_id / "content" / "a.txt").exists()
        assert (scratch / "note" / "a.txt").exists()

    @VIA
    def test_moving_with_content_in_neither_place_is_contested_and_kept(
        self, store: HoldStore, scratch: Path, tmp_path: Path, reconcile: Reconcile
    ) -> None:
        record = _held(store, scratch)
        (store.path / record.hold_id / "content").rename(tmp_path / "elsewhere")
        _patch(store, record.hold_id, state="moving")
        reconcile(store, scratch)
        assert _read(store, record.hold_id)["state"] == "contested"

    @VIA
    def test_restoring_with_no_content_is_restored(
        self, store: HoldStore, scratch: Path, reconcile: Reconcile
    ) -> None:
        record = _held(store, scratch)
        _patch(store, record.hold_id, state="restoring", restoring_to=str(scratch / "note"))
        (store.path / record.hold_id / "content").rename(scratch / "note")
        reconcile(store, scratch)
        assert _read(store, record.hold_id)["state"] == "restored"
        assert (scratch / "note" / "a.txt").read_text() == "hello"
        assert all(each.hold_id != record.hold_id for each in store.list().records)

    @VIA
    def test_restoring_with_content_and_no_destination_is_held(
        self, store: HoldStore, scratch: Path, reconcile: Reconcile
    ) -> None:
        record = _held(store, scratch)
        _patch(store, record.hold_id, state="restoring", restoring_to=str(scratch / "note"))
        reconcile(store, scratch)
        assert _read(store, record.hold_id)["state"] == "held"
        assert (store.path / record.hold_id / "content" / "a.txt").exists()

    @VIA
    def test_restoring_with_content_and_the_destination_present_is_contested(
        self, store: HoldStore, scratch: Path, reconcile: Reconcile
    ) -> None:
        record = _held(store, scratch)
        _patch(store, record.hold_id, state="restoring", restoring_to=str(scratch / "note"))
        _entry(scratch)
        reconcile(store, scratch)
        assert _read(store, record.hold_id)["state"] == "contested"
        assert (store.path / record.hold_id / "content" / "a.txt").exists()
        assert (scratch / "note" / "a.txt").exists()

    @VIA
    def test_restoring_with_content_in_neither_place_is_contested_and_kept(
        self, store: HoldStore, scratch: Path, tmp_path: Path, reconcile: Reconcile
    ) -> None:
        record = _held(store, scratch)
        _patch(store, record.hold_id, state="restoring", restoring_to=str(scratch / "note"))
        (store.path / record.hold_id / "content").rename(tmp_path / "elsewhere")
        reconcile(store, scratch)
        assert _read(store, record.hold_id)["state"] == "contested"

    def test_listing_an_absent_store_does_not_create_it(self, store: HoldStore) -> None:
        assert store.list().count == 0
        assert not store.path.exists()


class TestTornRecords:
    def _tear(self, store: HoldStore, scratch: Path, text: str) -> HeldRecord:
        record = _held(store, scratch)
        _record_path(store, record.hold_id).write_text(text)
        return record

    @pytest.mark.parametrize("text", ["", '{"state": "hel'])
    def test_a_torn_record_with_content_is_listed_with_its_path(
        self, store: HoldStore, scratch: Path, text: str
    ) -> None:
        record = self._tear(store, scratch, text)
        listing = store.list()
        assert record.hold_id in listing.torn
        assert listing.torn_content == (store.path / record.hold_id / "content",)

    def test_a_torn_record_restores_to_an_explicit_destination_and_name(
        self, store: HoldStore, scratch: Path
    ) -> None:
        record = self._tear(store, scratch, "")
        restored = store.restore(record.hold_id, to=scratch, name="back")
        assert restored.path == scratch / "back"
        assert (scratch / "back" / "a.txt").read_text() == "hello"
        assert store.list().count == 0

    def test_a_torn_record_needs_both_a_destination_and_a_name(
        self, store: HoldStore, scratch: Path
    ) -> None:
        record = self._tear(store, scratch, "")
        with pytest.raises(HoldRefused, match="destination"):
            store.restore(record.hold_id)
        with pytest.raises(HoldRefused, match="destination"):
            store.restore(record.hold_id, to=scratch)
        assert (store.path / record.hold_id / "content" / "a.txt").exists()

    def test_a_torn_restore_never_replaces_a_name_that_is_taken(
        self, store: HoldStore, scratch: Path
    ) -> None:
        record = self._tear(store, scratch, "")
        _entry(scratch, "back")
        with pytest.raises(HoldRefused, match="exists"):
            store.restore(record.hold_id, to=scratch, name="back")
        assert (store.path / record.hold_id / "content" / "a.txt").exists()


class TestRestoreRecordsItsIntent:
    def test_restoring_and_its_destination_are_on_disk_before_the_rename(
        self, store: HoldStore, scratch: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        record = _held(store, scratch)
        seen: list[dict[str, object]] = []
        real = scratch_hold_store._rename_between

        def watching(src_dir: Path, src: str, dst_dir: Path, dst: str) -> None:
            seen.append(_read(store, record.hold_id))
            real(src_dir, src, dst_dir, dst)

        monkeypatch.setattr(scratch_hold_store, "_rename_between", watching)
        store.restore(record.hold_id)
        assert seen[0]["state"] == "restoring"
        assert seen[0]["restoring_to"] == str(scratch / "note")
        assert _read(store, record.hold_id)["state"] == "restored"

    def test_a_restore_that_stops_after_the_rename_reads_as_restored(
        self, store: HoldStore, scratch: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        record = _held(store, scratch)

        real_write = store._write_record

        def write(hold_id: str, data: dict[str, object]) -> None:
            if data["state"] == "restored":
                raise KeyboardInterrupt("the process stopped after the rename")
            real_write(hold_id, data)

        monkeypatch.setattr(store, "_write_record", write)
        with pytest.raises(KeyboardInterrupt):
            store.restore(record.hold_id)
        monkeypatch.undo()
        assert _read(store, record.hold_id)["state"] == "restoring"
        assert store.list().count == 0
        assert _read(store, record.hold_id)["state"] == "restored"
        assert (scratch / "note" / "a.txt").read_text() == "hello"


class TestRenameDurability:
    """The rename reaches disk, in both directories, before the record that says so."""

    def _watch(self, monkeypatch: pytest.MonkeyPatch) -> list[str]:
        events: list[str] = []
        real_fsync = os.fsync
        real_replace = os.replace
        real_rename = os.rename
        real_between = scratch_hold_store._rename_between

        def fsync(fd: int) -> None:
            events.append(f"fsync {Path(f'/proc/self/fd/{fd}').readlink()}")
            real_fsync(fd)

        def replace(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
            events.append(f"replace {dst}")
            real_replace(src, dst)

        def rename(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
            events.append("rename")
            real_rename(src, dst)

        def between(src_dir: Path, src: str, dst_dir: Path, dst: str) -> None:
            events.append("rename")
            real_between(src_dir, src, dst_dir, dst)

        monkeypatch.setattr(os, "fsync", fsync)
        monkeypatch.setattr(os, "replace", replace)
        monkeypatch.setattr(os, "rename", rename)
        monkeypatch.setattr(scratch_hold_store, "_rename_between", between)
        return events

    def _between_rename_and_last_record(self, events: list[str], record_path: Path) -> list[str]:
        renamed = len(events) - 1 - events[::-1].index("rename")
        last = len(events) - 1 - events[::-1].index(f"replace {record_path}")
        assert renamed < last
        return events[renamed:last]

    def test_a_hold_syncs_the_id_and_origin_directories_before_the_held_record(
        self, store: HoldStore, scratch: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        events = self._watch(monkeypatch)
        record = _held(store, scratch)
        directory = store.path / record.hold_id
        between = self._between_rename_and_last_record(events, directory / "record.json")
        assert f"fsync {directory}" in between
        assert f"fsync {scratch}" in between

    def test_a_restore_syncs_the_id_and_destination_directories_before_the_restored_record(
        self, store: HoldStore, scratch: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        record = _held(store, scratch)
        events = self._watch(monkeypatch)
        store.restore(record.hold_id)
        directory = store.path / record.hold_id
        between = self._between_rename_and_last_record(events, directory / "record.json")
        assert f"fsync {directory}" in between
        assert f"fsync {scratch}" in between


class TestStepsAfterTheRenameRefuseNotRaise:
    """An OSError after the rename is a refusal; the record stays for the next reconcile."""

    def _fail_fsync_of(self, monkeypatch: pytest.MonkeyPatch, target: Path) -> None:
        real = scratch_hold_store._fsync_dir

        def fsync_dir(path: Path) -> None:
            if path == target:
                raise OSError(errno.EIO, "fsync failed")
            real(path)

        monkeypatch.setattr(scratch_hold_store, "_fsync_dir", fsync_dir)

    def _fail_record(self, store: HoldStore, monkeypatch: pytest.MonkeyPatch, state: str) -> None:
        real = store._write_record

        def write(hold_id: str, data: dict[str, object]) -> None:
            if data["state"] == state:
                raise OSError(errno.EIO, "record write failed")
            real(hold_id, data)

        monkeypatch.setattr(store, "_write_record", write)

    def _only_id(self, store: HoldStore) -> str:
        (directory,) = [each for each in store.path.iterdir() if each.is_dir()]
        return directory.name

    def _assert_hold_left_for_reconcile(
        self, store: HoldStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        hold_id = self._only_id(store)
        assert (store.path / hold_id / "content" / "a.txt").read_text() == "hello"
        assert _read(store, hold_id)["state"] == "moving"
        monkeypatch.undo()
        assert store.list().count == 1
        assert _read(store, hold_id)["state"] == "held"

    def _assert_restore_left_for_reconcile(
        self, store: HoldStore, scratch: Path, hold_id: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert (scratch / "note" / "a.txt").read_text() == "hello"
        assert _read(store, hold_id)["state"] == "restoring"
        monkeypatch.undo()
        assert store.list().count == 0
        assert _read(store, hold_id)["state"] == "restored"

    def test_a_hold_whose_origin_directory_sync_fails_is_refused(
        self, store: HoldStore, scratch: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _entry(scratch)
        self._fail_fsync_of(monkeypatch, scratch)
        with pytest.raises(HoldRefused, match="moved; the record will be settled"):
            store.hold(scratch, "note", now=NOW)
        self._assert_hold_left_for_reconcile(store, monkeypatch)

    def test_a_hold_whose_id_directory_sync_fails_is_refused(
        self, store: HoldStore, scratch: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _entry(scratch)
        real = scratch_hold_store._fsync_dir
        real_rename = Path.rename
        moved: list[Path] = []

        def rename(self: Path, target: Path) -> Path:
            moved.append(target)
            return real_rename(self, target)

        def fsync_dir(path: Path) -> None:
            if moved and path == moved[0].parent:
                raise OSError(errno.EIO, "fsync failed")
            real(path)

        monkeypatch.setattr(Path, "rename", rename)
        monkeypatch.setattr(scratch_hold_store, "_fsync_dir", fsync_dir)
        with pytest.raises(HoldRefused, match="moved; the record will be settled"):
            store.hold(scratch, "note", now=NOW)
        self._assert_hold_left_for_reconcile(store, monkeypatch)

    def test_a_hold_whose_held_record_write_fails_is_refused(
        self, store: HoldStore, scratch: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _entry(scratch)
        self._fail_record(store, monkeypatch, "held")
        with pytest.raises(HoldRefused, match="moved; the record will be settled"):
            store.hold(scratch, "note", now=NOW)
        self._assert_hold_left_for_reconcile(store, monkeypatch)

    def test_a_restore_whose_destination_sync_fails_is_refused(
        self, store: HoldStore, scratch: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        record = _held(store, scratch)
        self._fail_fsync_of(monkeypatch, scratch)
        with pytest.raises(HoldRefused, match="moved; the record will be settled"):
            store.restore(record.hold_id)
        self._assert_restore_left_for_reconcile(store, scratch, record.hold_id, monkeypatch)

    def test_a_restore_whose_id_directory_sync_fails_is_refused(
        self, store: HoldStore, scratch: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        record = _held(store, scratch)
        directory = store.path / record.hold_id
        real = scratch_hold_store._fsync_dir

        def fsync_dir(path: Path) -> None:
            if path == directory and not (directory / "content").exists():
                raise OSError(errno.EIO, "fsync failed")
            real(path)

        monkeypatch.setattr(scratch_hold_store, "_fsync_dir", fsync_dir)
        with pytest.raises(HoldRefused, match="moved; the record will be settled"):
            store.restore(record.hold_id)
        self._assert_restore_left_for_reconcile(store, scratch, record.hold_id, monkeypatch)

    def test_a_restore_whose_restored_record_write_fails_is_refused(
        self, store: HoldStore, scratch: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        record = _held(store, scratch)
        self._fail_record(store, monkeypatch, "restored")
        with pytest.raises(HoldRefused, match="moved; the record will be settled"):
            store.restore(record.hold_id)
        self._assert_restore_left_for_reconcile(store, scratch, record.hold_id, monkeypatch)


class TestInventoryAfterTheRenameStillPutsBack:
    def test_an_unreadable_tree_after_the_move_is_put_back_not_left_moving(
        self, store: HoldStore, scratch: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _entry(scratch)
        real = scratch_hold_store._inventory

        def inventory(root: Path) -> object:
            if store.path in root.parents:
                raise OSError(errno.EIO, "unreadable")
            return real(root)

        monkeypatch.setattr(scratch_hold_store, "_inventory", inventory)
        with pytest.raises(HoldRefused, match="unreadable.*put back|put back"):
            store.hold(scratch, "note", now=NOW)
        assert (scratch / "note" / "a.txt").read_text() == "hello"
        assert [each for each in store.path.iterdir() if each.is_dir()] == []


class TestEmptyIdDirectory:
    def test_an_id_directory_with_nothing_in_it_is_removed_by_a_list(
        self, store: HoldStore, scratch: Path
    ) -> None:
        _held(store, scratch)
        (store.path / "h-empty").mkdir()
        listing = store.list()
        assert not (store.path / "h-empty").exists()
        assert listing.torn == ()
        assert listing.count == 1

    def test_an_id_directory_with_content_and_no_record_is_kept_and_listed(
        self, store: HoldStore, scratch: Path
    ) -> None:
        (store.path / "h-stray" / "content").mkdir(parents=True)
        listing = store.list()
        assert (store.path / "h-stray" / "content").is_dir()
        assert listing.torn == ("h-stray",)

    def test_an_id_directory_with_another_node_and_no_record_is_kept(
        self, store: HoldStore, scratch: Path
    ) -> None:
        (store.path / "h-stray").mkdir(parents=True)
        (store.path / "h-stray" / "note.txt").write_text("x")
        assert store.list().torn == ("h-stray",)
        assert (store.path / "h-stray" / "note.txt").read_text() == "x"


class TestDroppedRecord:
    @pytest.fixture
    def logged(self, tmp_path: Path) -> HoldStore:
        return HoldStore(
            tmp_path / "main" / "untracked" / "scratch-held",
            HoldLimits(10, 10**6),
            events_path=tmp_path / "events.jsonl",
        )

    def _lose(self, store: HoldStore, scratch: Path, tmp_path: Path) -> HeldRecord:
        record = _held(store, scratch)
        (store.path / record.hold_id / "content").rename(tmp_path / "elsewhere")
        _patch(store, record.hold_id, state="moving")
        return record

    @VIA
    def test_a_moving_record_with_nothing_anywhere_is_logged_then_dropped(
        self, logged: HoldStore, scratch: Path, tmp_path: Path, reconcile: Reconcile
    ) -> None:
        record = self._lose(logged, scratch, tmp_path)
        written = _read(logged, record.hold_id)
        reconcile(logged, scratch)
        assert not (logged.path / record.hold_id).exists()
        lines = [json.loads(each) for each in (tmp_path / "events.jsonl").read_text().splitlines()]
        (dropped,) = [each for each in lines if each["event"] == "scratch-hold-dropped"]
        assert dropped["id"] == record.hold_id
        assert dropped["record"] == written
        assert logged.list().torn == ()

    @VIA
    def test_a_directory_holding_any_other_node_is_kept_contested(
        self, logged: HoldStore, scratch: Path, tmp_path: Path, reconcile: Reconcile
    ) -> None:
        record = self._lose(logged, scratch, tmp_path)
        stray = logged.path / record.hold_id / "stray"
        stray.write_text("keep")
        reconcile(logged, scratch)
        assert _read(logged, record.hold_id)["state"] == "contested"
        assert stray.read_text() == "keep"
        events = tmp_path / "events.jsonl"
        assert not events.exists() or "scratch-hold-dropped" not in events.read_text()
        reconcile(logged, scratch)
        assert stray.read_text() == "keep"
        assert _read(logged, record.hold_id)["state"] == "contested"

    def test_without_an_event_log_nothing_is_dropped(
        self, store: HoldStore, scratch: Path, tmp_path: Path
    ) -> None:
        record = self._lose(store, scratch, tmp_path)
        store.list()
        assert _read(store, record.hold_id)["state"] == "contested"
