"""The per-entry pointer records a scoped scratch retire reads for kept entries (Plan 00671 2.6)."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.scratch_pointer_records import (
    RECORD_MAX_AGE_SECONDS,
    PointerRecord,
    PointerRecords,
    record_checks,
)
from claude_code_hooks_daemon.core.scratch_walk import Node, NodeKind


def _identity(root: Path, path: Path) -> tuple[str, int, int, int]:
    info = os.lstat(path)
    return str(path.relative_to(root)), info.st_ino, info.st_mtime_ns, info.st_ctime_ns


def _record(root: Path, *paths: Path, at: float) -> PointerRecord:
    return PointerRecord(
        checks=tuple(_identity(root, path) for path in paths),
        root_ctime_ns=1,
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
    (path / "deep").mkdir(parents=True)
    (path / "deep" / ".git").write_text("gitdir: /elsewhere\n")
    return path


def _store(tmp_path: Path, entry: Path, at: float = 1000.0) -> PointerRecords:
    records = PointerRecords(tmp_path / "records.json")
    records.store(
        str(tmp_path),
        "entry",
        _record(tmp_path, entry, entry / "deep", entry / "deep" / ".git", at=at),
    )
    return records


def test_a_stored_record_is_found_after_a_save_and_a_reload(tmp_path: Path, entry: Path) -> None:
    first = _store(tmp_path, entry)
    first.save(1000.0)

    found = PointerRecords(tmp_path / "records.json").lookup(str(tmp_path), "entry", 1001.0)

    assert found == _record(tmp_path, entry, entry / "deep", entry / "deep" / ".git", at=1000.0)


def test_a_lookup_reads_only_the_checked_paths_and_lists_nothing(
    tmp_path: Path, entry: Path
) -> None:
    seen: list[Path] = []

    def lstat(path: Path) -> os.stat_result:
        seen.append(path)
        return os.lstat(path)

    found = _store(tmp_path, entry).lookup(str(tmp_path), "entry", 1001.0, lstat)

    assert found is not None
    assert seen == [entry, entry / "deep", entry / "deep" / ".git"]


def test_a_record_is_not_found_once_a_root_changed(tmp_path: Path, entry: Path) -> None:
    records = _store(tmp_path, entry)
    (entry / "new").write_text("x")

    assert records.lookup(str(tmp_path), "entry", 1001.0) is None


def test_a_record_is_not_found_once_a_deep_directory_changed(tmp_path: Path, entry: Path) -> None:
    records = _store(tmp_path, entry)
    (entry / "deep" / "new").write_text("x")

    assert records.lookup(str(tmp_path), "entry", 1001.0) is None


def test_a_record_is_not_found_once_a_marker_is_rewritten_in_place(
    tmp_path: Path, entry: Path
) -> None:
    records = _store(tmp_path, entry)
    before = os.lstat(entry / "deep").st_mtime_ns
    (entry / "deep" / ".git").write_text("gitdir: /somewhere/else\n")
    assert os.lstat(entry / "deep").st_mtime_ns == before

    assert records.lookup(str(tmp_path), "entry", 1001.0) is None


def test_a_record_is_not_found_once_a_checked_path_is_gone(tmp_path: Path, entry: Path) -> None:
    records = _store(tmp_path, entry)
    (entry / "deep" / ".git").unlink()

    assert records.lookup(str(tmp_path), "entry", 1001.0) is None


def test_a_record_is_not_found_once_it_is_old(tmp_path: Path, entry: Path) -> None:
    records = _store(tmp_path, entry)

    assert records.lookup(str(tmp_path), "entry", 1000.0 + RECORD_MAX_AGE_SECONDS) is None


def test_a_record_from_the_future_is_not_found(tmp_path: Path, entry: Path) -> None:
    records = _store(tmp_path, entry, at=5000.0)

    assert records.lookup(str(tmp_path), "entry", 1000.0) is None


def test_save_drops_records_that_are_no_longer_young(tmp_path: Path, entry: Path) -> None:
    records = _store(tmp_path, entry)
    records.save(1000.0 + RECORD_MAX_AGE_SECONDS + 1)

    assert PointerRecords(tmp_path / "records.json").lookup(str(tmp_path), "entry", 1000.0) is None


@pytest.mark.parametrize(
    "content",
    ["not json", "[]", '{"r": 5}', '{"r": {"e": {"ino": 1}}}', '{"r": {"e": {"checks": []}}}'],
)
def test_a_damaged_file_means_no_records(tmp_path: Path, content: str) -> None:
    path = tmp_path / "records.json"
    path.write_text(content)

    assert PointerRecords(path).lookup("r", "e", 1.0) is None


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]


def test_a_damaged_record_is_reported_and_walked_live_while_a_sound_one_still_holds(
    tmp_path: Path, entry: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "records.json"
    _store(tmp_path, entry).save(1000.0)
    saved = json.loads(path.read_text())
    saved[str(tmp_path)]["broken"] = {"ino": 1}
    path.write_text(json.dumps(saved))

    records = PointerRecords(path)
    with caplog.at_level(logging.DEBUG):
        proven = records.lookup(str(tmp_path), "broken", 1001.0)
        sound = records.lookup(str(tmp_path), "entry", 1001.0)

    assert proven is None, "no proof is taken from a damaged record"
    assert sound is not None
    assert records.damaged == (f"{tmp_path}: broken",)
    assert any("damaged" in message for message in _warnings(caplog))


@pytest.mark.parametrize("content", ["not json", None], ids=["bad-json", "not-a-file"])
def test_an_unreadable_file_is_reported_and_no_entry_is_proven(
    tmp_path: Path, entry: Path, caplog: pytest.LogCaptureFixture, content: str | None
) -> None:
    path = tmp_path / "records.json"
    if content is None:
        path.mkdir()
    else:
        path.write_text(content)

    records = PointerRecords(path)
    with caplog.at_level(logging.DEBUG):
        proven = records.lookup(str(tmp_path), "entry", 1001.0)

    assert proven is None
    assert records.damaged == (str(path),)
    assert any("unreadable" in message for message in _warnings(caplog))


def test_a_save_after_a_damaged_record_drops_it_and_the_next_run_reads_the_sound_one(
    tmp_path: Path, entry: Path
) -> None:
    path = tmp_path / "records.json"
    _store(tmp_path, entry).save(1000.0)
    saved = json.loads(path.read_text())
    saved[str(tmp_path)]["broken"] = {"ino": 1}
    path.write_text(json.dumps(saved))
    records = PointerRecords(path)
    records.store(str(tmp_path), "fresh", _record(tmp_path, entry, entry / "deep", at=1000.0))

    records.save(1000.0)
    again = PointerRecords(path)

    assert again.lookup(str(tmp_path), "fresh", 1001.0) is not None
    assert again.lookup(str(tmp_path), "entry", 1001.0) is not None
    assert again.damaged == ()


def test_a_new_record_is_kept_after_a_damaged_file_and_replaces_it(
    tmp_path: Path, entry: Path
) -> None:
    path = tmp_path / "records.json"
    path.write_text("not json")
    records = PointerRecords(path)
    records.store(str(tmp_path), "entry", _record(tmp_path, entry, entry / "deep", at=1000.0))
    records.save(1000.0)

    again = PointerRecords(path)

    assert again.lookup(str(tmp_path), "entry", 1001.0) is not None
    assert again.damaged == ()


def test_an_unwritable_file_is_logged_and_not_raised(tmp_path: Path, entry: Path) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_text("a file, not a directory")
    records = PointerRecords(blocker / "records.json")
    records.store(str(tmp_path), "entry", _record(tmp_path, entry, at=1000.0))

    records.save(1000.0)

    assert not (blocker / "records.json").exists()


def _node(path: str, kind: NodeKind) -> Node:
    return Node(path, kind, 0, ino=1, mtime_ns=2, ctime_ns=3)


def test_record_checks_cover_directories_and_the_files_a_pointer_is_read_from() -> None:
    nodes = [
        _node("e", NodeKind.DIRECTORY),
        _node("e/plain.txt", NodeKind.FILE),
        _node("e/wt/.git", NodeKind.FILE),
        _node("e/r/.git", NodeKind.DIRECTORY),
        _node("e/r/.git/commondir", NodeKind.FILE),
        _node("e/r/.git/objects/info/alternates", NodeKind.FILE),
        _node("e/r/.git/HEAD", NodeKind.FILE),
    ]

    checked = {path for path, *_ in record_checks(nodes, ["e/wt/.git", "e/r/.git"])}

    assert checked == {
        "e",
        "e/wt/.git",
        "e/r/.git",
        "e/r/.git/commondir",
        "e/r/.git/objects/info/alternates",
    }
