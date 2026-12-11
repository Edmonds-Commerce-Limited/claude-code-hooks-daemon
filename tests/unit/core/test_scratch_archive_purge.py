"""One-shot purge of the scratch archive store (Plan 00657)."""

from __future__ import annotations

import json
from pathlib import Path

from claude_code_hooks_daemon.core.scratch_archive import ArchiveStore
from claude_code_hooks_daemon.core.scratch_archive_purge import purge_archives


def _store(path: Path) -> None:
    with ArchiveStore.open(path):
        pass
    (path / "a1.tar").write_bytes(b"x" * 100)
    (path / "a2.tar.gz").write_bytes(b"y" * 50)
    (path / "index.jsonl").write_text("{}\n")
    (path / "events.jsonl").write_text("{}\n")


def test_a_dry_run_counts_and_deletes_nothing(tmp_path: Path) -> None:
    store = tmp_path / "scratch-archive"
    _store(store)
    events = tmp_path / "events.jsonl"
    report = purge_archives(store, apply=False, events_path=events, now=1.0)
    assert (report.archives, report.applied) == (2, False)
    assert report.bytes >= 150
    assert (store / "a1.tar").exists()
    assert not events.exists()


def test_apply_deletes_every_archive_and_the_index_and_writes_one_event(tmp_path: Path) -> None:
    store = tmp_path / "scratch-archive"
    _store(store)
    events = tmp_path / "events.jsonl"
    report = purge_archives(store, apply=True, events_path=events, now=2.0)
    assert report.applied is True
    assert sorted(each.name for each in store.iterdir()) == ["lock"]
    lines = [json.loads(line) for line in events.read_text().splitlines()]
    assert len(lines) == 1
    assert lines[0]["event"] == "scratch-archive-purge"
    assert lines[0]["archives"] == 2
    assert lines[0]["bytes"] == report.bytes


def test_no_store_is_an_empty_report(tmp_path: Path) -> None:
    report = purge_archives(
        tmp_path / "none", apply=True, events_path=tmp_path / "e.jsonl", now=3.0
    )
    assert (report.archives, report.bytes) == (0, 0)
    assert not (tmp_path / "e.jsonl").exists()


def test_a_locked_store_is_refused(tmp_path: Path) -> None:
    store_path = tmp_path / "scratch-archive"
    _store(store_path)
    with ArchiveStore.open(store_path) as held, held.lock():
        try:
            purge_archives(store_path, apply=True, events_path=tmp_path / "e.jsonl", now=4.0)
        except Exception as exc:
            assert "lock" in str(exc).lower() or "busy" in type(exc).__name__.lower()
        else:
            raise AssertionError("a store held by another sweep must be refused")
    assert (store_path / "a1.tar").exists()
