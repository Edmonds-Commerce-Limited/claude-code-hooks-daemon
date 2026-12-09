"""Where the next scratch walk starts (issue #617): a cut-short walk resumes, not restarts."""

from __future__ import annotations

import json
from pathlib import Path

from claude_code_hooks_daemon.core.scratch_walk_cursor import (
    WalkCursor,
    read_cursor,
    rotate,
    write_cursor,
)


class TestRotate:
    def test_no_cursor_keeps_the_order(self) -> None:
        assert rotate(["a", "b", "c"], None) == ["a", "b", "c"]

    def test_the_cursor_entry_comes_first_and_the_rest_wrap(self) -> None:
        assert rotate(["a", "b", "c", "d"], "c") == ["c", "d", "a", "b"]

    def test_a_vanished_cursor_entry_starts_at_the_next_name(self) -> None:
        assert rotate(["a", "b", "d"], "c") == ["d", "a", "b"]

    def test_a_cursor_past_every_name_wraps_to_the_first(self) -> None:
        assert rotate(["a", "b"], "z") == ["a", "b"]


class TestCursorFile:
    def test_a_written_cursor_is_read_back_for_its_root_only(self, tmp_path: Path) -> None:
        path = tmp_path / "state" / "cursor.json"
        write_cursor(path, "/r1", "m")
        write_cursor(path, "/r2", "x")
        assert read_cursor(path, "/r1") == "m"
        assert read_cursor(path, "/r2") == "x"
        assert read_cursor(path, "/r3") is None

    def test_a_finished_walk_clears_its_root(self, tmp_path: Path) -> None:
        path = tmp_path / "cursor.json"
        write_cursor(path, "/r1", "m")
        write_cursor(path, "/r1", None)
        assert read_cursor(path, "/r1") is None
        assert json.loads(path.read_text(encoding="utf-8")) == {}

    def test_an_unchanged_cursor_writes_nothing(self, tmp_path: Path) -> None:
        # A dry run whose walk finished leaves the tree exactly as it found it.
        path = tmp_path / "state" / "cursor.json"
        write_cursor(path, "/r", None)
        assert not path.parent.exists()
        write_cursor(path, "/r", "b")
        before = path.stat().st_mtime_ns
        path.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
        written = path.stat().st_mtime_ns
        write_cursor(path, "/r", "b")
        assert path.stat().st_mtime_ns == written >= before

    def test_no_file_is_no_cursor(self, tmp_path: Path) -> None:
        assert read_cursor(tmp_path / "absent.json", "/r") is None

    def test_a_damaged_file_is_no_cursor_and_is_replaced(self, tmp_path: Path) -> None:
        # The cursor only orders the walk; it never decides what is packed.
        path = tmp_path / "cursor.json"
        path.write_text("{not json", encoding="utf-8")
        assert read_cursor(path, "/r") is None
        write_cursor(path, "/r", "b")
        assert read_cursor(path, "/r") == "b"

    def test_a_non_string_value_is_no_cursor(self, tmp_path: Path) -> None:
        path = tmp_path / "cursor.json"
        path.write_text(json.dumps({"/r": 5}), encoding="utf-8")
        assert read_cursor(path, "/r") is None


class TestWalkCursor:
    """One run reads the cursor once, so every classification of the run starts alike."""

    def test_the_start_is_read_once_per_root(self, tmp_path: Path) -> None:
        path = tmp_path / "cursor.json"
        write_cursor(path, "/r", "c")
        cursor = WalkCursor(path)
        assert cursor.start("/r") == "c"
        write_cursor(path, "/r", "x")
        assert cursor.start("/r") == "c"
        assert cursor.start("/other") is None

    def test_recording_writes_for_the_next_run_and_keeps_this_runs_start(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "cursor.json"
        cursor = WalkCursor(path)
        assert cursor.start("/r") is None
        cursor.record("/r", "e")
        assert cursor.start("/r") is None
        assert read_cursor(path, "/r") == "e"
        assert WalkCursor(path).start("/r") == "e"
