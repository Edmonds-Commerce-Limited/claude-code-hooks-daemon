"""The small per-session record of the merges a seat made (Plan 00665 A1).

The hook path writes it with no git network call; the hygiene runner reads it later.
Only the recording session's own, fresh, well-formed entries are ever honoured.
"""

from __future__ import annotations

import json
import logging
import threading
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import owner_merge_record
from claude_code_hooks_daemon.core.owner_merge_record import (
    MAX_AGE_SECONDS,
    MAX_ENTRIES,
    OwnedMerge,
    drop_owned,
    read_owned,
    record_merges,
)
from tests.load_scaling import scaled_seconds

NOW = 1_000_000.0


def _merge(name: str, session: str = "s1", at: float = NOW) -> OwnedMerge:
    return OwnedMerge(name=name, target="main", tip="a" * 40, session_id=session, recorded_at=at)


def test_a_recorded_merge_is_read_back(tmp_path: Path) -> None:
    record_merges(tmp_path, "s1", [_merge("feat")])
    assert read_owned(tmp_path, "s1", now=NOW + 5) == (_merge("feat"),)


def test_nothing_recorded_reads_empty(tmp_path: Path) -> None:
    assert read_owned(tmp_path, "s1", now=NOW) == ()


def test_another_sessions_entry_is_not_honoured(tmp_path: Path) -> None:
    record_merges(tmp_path, "s2", [_merge("feat", session="s2")])
    assert read_owned(tmp_path, "s1", now=NOW) == ()


def test_an_entry_naming_another_session_inside_my_file_is_ignored(tmp_path: Path) -> None:
    record_merges(tmp_path, "s1", [_merge("mine"), _merge("forged", session="s2")])
    assert [m.name for m in read_owned(tmp_path, "s1", now=NOW)] == ["mine"]


def test_a_stale_entry_is_ignored(tmp_path: Path) -> None:
    record_merges(tmp_path, "s1", [_merge("old", at=NOW - MAX_AGE_SECONDS - 1)])
    assert read_owned(tmp_path, "s1", now=NOW) == ()


def test_a_malformed_file_reads_empty(tmp_path: Path) -> None:
    record_merges(tmp_path, "s1", [_merge("feat")])
    (path,) = list(tmp_path.rglob("*.json"))
    path.write_text("{not json", encoding="utf-8")
    assert read_owned(tmp_path, "s1", now=NOW) == ()
    path.write_text(json.dumps({"merges": [{"name": 3}]}), encoding="utf-8")
    assert read_owned(tmp_path, "s1", now=NOW) == ()


def test_recording_again_adds_and_replaces_by_name(tmp_path: Path) -> None:
    record_merges(tmp_path, "s1", [_merge("a")])
    record_merges(tmp_path, "s1", [_merge("b"), _merge("a", at=NOW + 1)])
    found = {m.name: m.recorded_at for m in read_owned(tmp_path, "s1", now=NOW + 2)}
    assert found == {"a": NOW + 1, "b": NOW}


def test_the_record_is_bounded(tmp_path: Path) -> None:
    record_merges(tmp_path, "s1", [_merge(f"b{i}", at=NOW + i) for i in range(MAX_ENTRIES + 10)])
    found = read_owned(tmp_path, "s1", now=NOW + MAX_ENTRIES + 10)
    assert len(found) == MAX_ENTRIES
    assert "b0" not in {m.name for m in found}


def test_dropping_removes_only_the_named_entries(tmp_path: Path) -> None:
    record_merges(tmp_path, "s1", [_merge("a"), _merge("b")])
    drop_owned(tmp_path, "s1", ["a"])
    assert [m.name for m in read_owned(tmp_path, "s1", now=NOW)] == ["b"]


def test_dropping_the_last_entry_leaves_nothing(tmp_path: Path) -> None:
    record_merges(tmp_path, "s1", [_merge("a")])
    drop_owned(tmp_path, "s1", ["a"])
    assert read_owned(tmp_path, "s1", now=NOW) == ()
    assert not list(tmp_path.rglob("*.json"))


_WRITERS = [f"b{i}" for i in range(16)]


def _record_all_at_once(tmp_path: Path) -> set[str]:
    """Start every writer together and return the names the record holds afterwards."""
    start = threading.Barrier(len(_WRITERS))

    def record(name: str) -> None:
        start.wait()
        record_merges(tmp_path, "s1", [_merge(name)])

    threads = [threading.Thread(target=record, args=(name,)) for name in _WRITERS]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return {m.name for m in read_owned(tmp_path, "s1", now=NOW)}


def _skips(caplog: pytest.LogCaptureFixture) -> int:
    return sum(
        1
        for r in caplog.records
        if r.name == owner_merge_record.__name__ and "this write is skipped" in r.getMessage()
    )


def test_concurrent_writers_each_land_or_log_their_skip(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """The lock wait is bounded, so under load a writer may skip; none is lost silently.

    A writer that took the lock must be in the record (the read-modify-write is
    serialised), and every writer that did not must have logged its skip.
    """
    caplog.set_level(logging.WARNING, logger=owner_merge_record.__name__)
    landed = _record_all_at_once(tmp_path)
    assert landed <= set(_WRITERS)
    assert len(landed) + _skips(caplog) == len(_WRITERS)


def test_concurrent_writers_all_land_when_none_runs_out_of_time(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With a wait no writer can exhaust, the serialised record keeps every entry."""
    monkeypatch.setattr(owner_merge_record, "LOCK_WAIT_SECONDS", 600.0)
    caplog.set_level(logging.WARNING, logger=owner_merge_record.__name__)
    assert _record_all_at_once(tmp_path) == set(_WRITERS)
    assert _skips(caplog) == 0


def test_a_held_lock_makes_recording_return_promptly_without_writing(tmp_path: Path) -> None:
    import fcntl
    import time

    from claude_code_hooks_daemon.core.owner_merge_record import LOCK_NAME, RECORD_DIR

    lock_dir = tmp_path / RECORD_DIR
    lock_dir.mkdir()
    with (lock_dir / LOCK_NAME).open("a") as holder:
        fcntl.flock(holder, fcntl.LOCK_EX)
        started = time.monotonic()
        record_merges(tmp_path, "s1", [_merge("feat")])
        drop_owned(tmp_path, "s1", ["feat"])
        assert time.monotonic() - started < scaled_seconds(1.0)
    assert read_owned(tmp_path, "s1", now=NOW) == ()
    assert not list(lock_dir.glob("*.json"))


def test_one_shared_lock_file_serves_every_session(tmp_path: Path) -> None:
    record_merges(tmp_path, "s1", [_merge("a")])
    record_merges(tmp_path, "s2", [_merge("b", session="s2")])
    drop_owned(tmp_path, "s1", ["a"])
    assert [p.name for p in tmp_path.rglob("*.lock")] == [".lock"]
