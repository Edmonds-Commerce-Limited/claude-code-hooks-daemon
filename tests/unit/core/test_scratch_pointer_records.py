"""The per-entry pointer records a scoped scratch retire reads for kept entries (Plan 00671 2.6)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.scratch_pointer_records import (
    RECORD_MAX_AGE_SECONDS,
    PointerRecord,
    PointerRecords,
)

_ROOT = "/p/untracked/scratch"


def _record(info: os.stat_result, at: float) -> PointerRecord:
    return PointerRecord(
        ino=info.st_ino,
        mtime_ns=info.st_mtime_ns,
        ctime_ns=info.st_ctime_ns,
        recorded_at=at,
        kind="directory",
        git_markers=(".git",),
        directories=2,
        files=3,
        bytes=10,
        into=(("other", "wt/.git"),),
        holds_git_data=True,
    )


@pytest.fixture
def entry(tmp_path: Path) -> Path:
    path = tmp_path / "entry"
    path.mkdir()
    return path


def test_a_stored_record_is_found_after_a_save_and_a_reload(tmp_path: Path, entry: Path) -> None:
    info = os.lstat(entry)
    first = PointerRecords(tmp_path / "records.json")
    first.store(_ROOT, "entry", _record(info, 1000.0))
    first.save(1000.0)

    found = PointerRecords(tmp_path / "records.json").lookup(_ROOT, "entry", info, 1001.0)

    assert found == _record(info, 1000.0)


def test_a_record_is_not_found_once_the_entry_inode_changed(tmp_path: Path, entry: Path) -> None:
    records = PointerRecords(tmp_path / "records.json")
    records.store(_ROOT, "entry", _record(os.lstat(entry), 1000.0))
    (entry / "new").write_text("x")

    assert records.lookup(_ROOT, "entry", os.lstat(entry), 1001.0) is None


def test_a_record_is_not_found_once_it_is_old(tmp_path: Path, entry: Path) -> None:
    info = os.lstat(entry)
    records = PointerRecords(tmp_path / "records.json")
    records.store(_ROOT, "entry", _record(info, 1000.0))

    assert records.lookup(_ROOT, "entry", info, 1000.0 + RECORD_MAX_AGE_SECONDS) is None


def test_a_record_from_the_future_is_not_found(tmp_path: Path, entry: Path) -> None:
    info = os.lstat(entry)
    records = PointerRecords(tmp_path / "records.json")
    records.store(_ROOT, "entry", _record(info, 5000.0))

    assert records.lookup(_ROOT, "entry", info, 1000.0) is None


def test_save_drops_records_that_are_no_longer_young(tmp_path: Path, entry: Path) -> None:
    info = os.lstat(entry)
    records = PointerRecords(tmp_path / "records.json")
    records.store(_ROOT, "entry", _record(info, 1000.0))
    records.save(1000.0 + RECORD_MAX_AGE_SECONDS + 1)

    assert PointerRecords(tmp_path / "records.json").lookup(_ROOT, "entry", info, 1000.0) is None


@pytest.mark.parametrize("content", ["not json", "[]", '{"r": 5}', '{"r": {"e": {"ino": 1}}}'])
def test_a_damaged_file_means_no_records(tmp_path: Path, entry: Path, content: str) -> None:
    path = tmp_path / "records.json"
    path.write_text(content)

    assert PointerRecords(path).lookup("r", "e", os.lstat(entry), 1.0) is None


def test_an_unwritable_file_is_logged_and_not_raised(tmp_path: Path, entry: Path) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_text("a file, not a directory")
    records = PointerRecords(blocker / "records.json")
    records.store(_ROOT, "entry", _record(os.lstat(entry), 1000.0))

    records.save(1000.0)

    assert not (blocker / "records.json").exists()
