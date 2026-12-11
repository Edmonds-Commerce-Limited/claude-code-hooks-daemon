"""Completeness, keep and expiry of archives in the store (Plan 00627 Task 3.6).

DESIGN.md section 5.2 step 7: a later sweep removes an archive whose retention
has passed, after re-checking that no keep record or new reference covers it.
Expiry writes its ``expired`` event BEFORE the unlink, so a crash between the
two leaves an event a rerun finishes, never an unrecorded deletion.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.scratch_archive import (
    EVENTS_NAME,
    INDEX_NAME,
    ArchiveRecord,
    ArchiveStore,
    ExpiredEvent,
    KeepEvent,
    StoreRefused,
    archive_file_name,
)
from claude_code_hooks_daemon.core.scratch_archive_expire import (
    Incomplete,
    KeepRefused,
    complete_records,
    keep,
    records_of,
)
from tests.support.archive_ids import new_archive_id

NOW = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
PACKED = "2026-11-20T00:00:00+00:00"
RETENTION = {"DISPOSABLE": 12.0, "UNCERTAIN": 168.0}


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ArchiveStore]:
    with ArchiveStore.open(tmp_path / "scratch-archive") as opened:
        with opened.lock():
            yield opened


def _record(
    archive_id: str,
    *,
    path: str = "untracked/scratch/e",
    verdict: str = "DISPOSABLE",
    expires_at: str | None = "2026-11-20T12:00:00+00:00",
    packed_at: str = PACKED,
    sha: str = "a" * 64,
    size: int = 10,
) -> ArchiveRecord:
    return ArchiveRecord(
        archive_id=archive_id,
        original_path=path,
        checkout="main",
        verdict=verdict,
        proof_ids=("P1",),
        packed_at=packed_at,
        expires_at=expires_at,
        counts={"file": 1},
        archive_size=size,
        sha256=sha,
        skipped=(),
        restore_command="x",
    )


def _archive(store: ArchiveStore, archive_id: str, data: bytes = b"0123456789") -> None:
    fd = store.create_archive(archive_id)
    os.write(fd, data)
    os.close(fd)


def _present(store: ArchiveStore, archive_id: str) -> bool:
    return (store.path / archive_file_name(archive_id)).exists()


def _write_raw(store: ArchiveStore, name: str, data: bytes) -> None:
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600, dir_fd=store.dir_fd)
    os.write(fd, data)
    os.close(fd)


def _never(_records: tuple[ArchiveRecord, ...]) -> bool:
    return False


def _clock(at: datetime = NOW + timedelta(hours=1)) -> Callable[[], datetime]:
    return lambda: at


# --- completeness -------------------------------------------------------------


class TestComplete:
    def test_a_recorded_id_is_complete(self, store: ArchiveStore) -> None:
        archive_id = new_archive_id()
        store.append(_record(archive_id))
        records = complete_records(store.read_index(), store.read_events(), archive_id)
        assert [r.archive_id for r in records] == [archive_id]

    def test_every_record_of_a_batch_is_returned(self, store: ArchiveStore) -> None:
        archive_id = new_archive_id()
        store.append(_record(archive_id, path="d/a"))
        store.append(_record(archive_id, path="d/b"))
        index = store.read_index()
        assert index.by_id(archive_id) is not None
        assert [r.original_path for r in records_of(index, archive_id)] == ["d/a", "d/b"]
        records = complete_records(index, store.read_events(), archive_id)
        assert len(records) == 2

    def test_an_unknown_id_is_incomplete(self, store: ArchiveStore) -> None:
        with pytest.raises(Incomplete, match="no record"):
            complete_records(store.read_index(), store.read_events(), new_archive_id())

    def test_a_torn_index_is_incomplete(self, store: ArchiveStore) -> None:
        archive_id = new_archive_id()
        store.append(_record(archive_id))
        _write_raw(store, INDEX_NAME, b'{"archive_id": "x')
        with pytest.raises(Incomplete, match="torn"):
            complete_records(store.read_index(), store.read_events(), archive_id)

    @pytest.mark.parametrize("field", ["sha", "size"])
    def test_records_that_disagree_are_incomplete(self, store: ArchiveStore, field: str) -> None:
        archive_id = new_archive_id()
        store.append(_record(archive_id, path="d/a"))
        if field == "sha":
            store.append(_record(archive_id, path="d/b", sha="b" * 64))
        else:
            store.append(_record(archive_id, path="d/b", size=11))
        with pytest.raises(Incomplete, match="disagree"):
            complete_records(store.read_index(), store.read_events(), archive_id)

    def test_an_expired_id_is_incomplete(self, store: ArchiveStore) -> None:
        archive_id = new_archive_id()
        store.append(_record(archive_id))
        store.append_event(ExpiredEvent(archive_id=archive_id, at=NOW.isoformat()))
        with pytest.raises(Incomplete, match="expired"):
            complete_records(store.read_index(), store.read_events(), archive_id)


# --- keep -------------------------------------------------------------------------


def _keep(
    store: ArchiveStore,
    archive_id: str,
    *,
    reason: str = "still reading the notes",
    until: datetime = NOW + timedelta(hours=48),
    now: datetime = NOW,
    max_hours: float = 168.0,
    max_keeps: int = 3,
    entry: str | None = None,
) -> KeepEvent:
    return keep(
        store,
        archive_id,
        reason=reason,
        until=until,
        now=now,
        max_hours=max_hours,
        max_keeps=max_keeps,
        retention_hours=RETENTION,
        entry=entry,
    )


class TestKeep:
    def test_a_keep_is_recorded_with_its_normalised_reason(self, store: ArchiveStore) -> None:
        archive_id = new_archive_id()
        store.append(_record(archive_id))
        event = _keep(store, archive_id, reason="  still   reading\tthe notes ")
        assert event.reason == "still reading the notes"
        assert event.original_path == "untracked/scratch/e"
        assert store.read_events().events == (event,)

    def test_a_keep_needs_the_lock(self, tmp_path: Path) -> None:
        with ArchiveStore.open(tmp_path / "scratch-archive") as unlocked:
            with pytest.raises(StoreRefused, match="lock"):
                _keep(unlocked, new_archive_id())

    @pytest.mark.parametrize("reason", ["", "   ", "\n\t", "x" * 501])
    def test_an_empty_or_huge_reason_is_refused(self, store: ArchiveStore, reason: str) -> None:
        archive_id = new_archive_id()
        store.append(_record(archive_id))
        with pytest.raises(KeepRefused, match="reason"):
            _keep(store, archive_id, reason=reason)
        assert store.read_events().events == ()

    def test_a_repeated_reason_is_refused_whatever_its_spacing_or_case(
        self, store: ArchiveStore
    ) -> None:
        archive_id = new_archive_id()
        store.append(_record(archive_id))
        _keep(store, archive_id, reason="Still reading")
        with pytest.raises(KeepRefused, match="repeat"):
            _keep(store, archive_id, reason="  still   READING ", until=NOW + timedelta(hours=96))

    def test_keeps_are_capped(self, store: ArchiveStore) -> None:
        archive_id = new_archive_id()
        store.append(_record(archive_id))
        for n in range(3):
            _keep(store, archive_id, reason=f"reason {n}", until=NOW + timedelta(hours=20 + n))
        with pytest.raises(KeepRefused, match="cap"):
            _keep(store, archive_id, reason="reason 4", until=NOW + timedelta(hours=40))

    def test_until_is_bounded(self, store: ArchiveStore) -> None:
        archive_id = new_archive_id()
        store.append(_record(archive_id))
        with pytest.raises(KeepRefused, match="bound"):
            _keep(store, archive_id, until=NOW + timedelta(hours=169))
        with pytest.raises(KeepRefused, match="future"):
            _keep(store, archive_id, until=NOW)

    def test_a_keep_that_does_not_extend_the_expiry_is_refused(self, store: ArchiveStore) -> None:
        archive_id = new_archive_id()
        store.append(_record(archive_id))
        _keep(store, archive_id, reason="first", until=NOW + timedelta(hours=48))
        with pytest.raises(KeepRefused, match="extend"):
            _keep(store, archive_id, reason="second", until=NOW + timedelta(hours=24))

    def test_retention_counts_toward_the_expiry_a_keep_must_pass(self, store: ArchiveStore) -> None:
        archive_id = new_archive_id()
        store.append(_record(archive_id, verdict="UNCERTAIN"))
        # packed_at + 168h is later than until, so the keep would extend nothing.
        with pytest.raises(KeepRefused, match="extend"):
            _keep(store, archive_id, until=NOW + timedelta(hours=24))

    def test_a_null_expiry_cannot_be_kept(self, store: ArchiveStore) -> None:
        archive_id = new_archive_id()
        store.append(_record(archive_id, verdict="REFERENCED", expires_at=None))
        with pytest.raises(KeepRefused, match="never expires"):
            _keep(store, archive_id)

    def test_naive_instants_are_refused(self, store: ArchiveStore) -> None:
        archive_id = new_archive_id()
        store.append(_record(archive_id))
        with pytest.raises(KeepRefused, match="zone"):
            _keep(store, archive_id, until=datetime(2026, 11, 22, 0, 0))
        with pytest.raises(KeepRefused, match="zone"):
            _keep(store, archive_id, now=datetime(2026, 11, 20, 0, 0))

    def test_an_expired_or_unknown_id_is_refused(self, store: ArchiveStore) -> None:
        archive_id = new_archive_id()
        store.append(_record(archive_id))
        store.append_event(ExpiredEvent(archive_id=archive_id, at=NOW.isoformat()))
        with pytest.raises(KeepRefused, match="expired"):
            _keep(store, archive_id)
        with pytest.raises(KeepRefused, match="no record"):
            _keep(store, new_archive_id())

    def test_a_batch_keep_names_its_entry(self, store: ArchiveStore) -> None:
        archive_id = new_archive_id()
        store.append(_record(archive_id, path="d/a"))
        store.append(_record(archive_id, path="d/b"))
        with pytest.raises(KeepRefused, match="entry"):
            _keep(store, archive_id)
        with pytest.raises(KeepRefused, match="entry"):
            _keep(store, archive_id, entry="d/c")
        assert _keep(store, archive_id, entry="d/b").original_path == "d/b"

    def test_a_torn_events_tail_is_cut_by_the_keep(self, store: ArchiveStore) -> None:
        archive_id = new_archive_id()
        store.append(_record(archive_id))
        _write_raw(store, EVENTS_NAME, b'{"kind": "ke')
        event = _keep(store, archive_id)
        read = store.read_events()
        assert read.events == (event,)
        assert not read.torn_tail
