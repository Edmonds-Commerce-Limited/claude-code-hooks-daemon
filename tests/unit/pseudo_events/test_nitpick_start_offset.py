"""The first nitpick read of a session starts at the daemon's start, not at byte 0.

Plan 00648 Task 2.5. After a daemon restart a session's in-memory offset is 0,
and parsing the whole transcript only to discard every record written before
the daemon started cost hundreds of MB. The first read now finds the first
record at or after the start time by scanning backwards.
"""

from __future__ import annotations

import json
import threading
import tracemalloc
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

from claude_code_hooks_daemon.constants.protocol import HookInputField
from claude_code_hooks_daemon.core.transcript_reader import TranscriptReader
from claude_code_hooks_daemon.pseudo_events.nitpick import NitpickSetup

DAEMON_START = datetime(2026, 8, 13, 12, 0, tzinfo=UTC)
OLD_RECORD_COUNT = 5
NEW_RECORD_COUNT = 3
# Bytes of pre-start records in the memory test, and the traced peak the first
# call may reach: far below the file, so the file cannot have been parsed whole.
MEMORY_TEST_OLD_BYTES = 6 * 1024 * 1024
MEMORY_TEST_PEAK_BOUND_BYTES = 1024 * 1024
MEMORY_TEST_RECORD_TEXT_BYTES = 2000
# Upper bound on how long a thread may be waited on in the lock tests.
BLOCK_TIMEOUT_SECONDS = 10.0


def _stamp(when: datetime) -> str:
    return when.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _entry(uuid: str, text: str, when: datetime | None) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "type": "assistant",
        "uuid": uuid,
        "message": {"role": "assistant", "content": [{"type": "text", "text": text}]},
    }
    if when is not None:
        entry["timestamp"] = _stamp(when)
    return entry


def _write(path: Path, entries: list[dict[str, Any]]) -> list[int]:
    """Write ``entries`` as JSONL; return each record's starting byte offset."""
    offsets: list[int] = []
    position = 0
    with path.open("wb") as handle:
        for entry in entries:
            data = (json.dumps(entry) + "\n").encode()
            offsets.append(position)
            handle.write(data)
            position += len(data)
    return offsets


def _old(index: int) -> dict[str, Any]:
    return _entry(f"old-{index}", f"old {index}", DAEMON_START - timedelta(hours=1, minutes=index))


def _new(index: int) -> dict[str, Any]:
    return _entry(f"new-{index}", f"new {index}", DAEMON_START + timedelta(minutes=index))


def _stored_offset(setup: NitpickSetup, session: str = "s") -> int:
    state = setup.get_state(session)
    assert state is not None
    return state.last_byte_offset


def _offsets_read(setup: NitpickSetup, path: Path, session: str = "s") -> list[int]:
    """Run one fire and return the offsets handed to ``read_incremental``."""
    seen: list[int] = []
    original = TranscriptReader.read_incremental

    def spy(self: TranscriptReader, transcript_path: str, byte_offset: int) -> Any:
        seen.append(byte_offset)
        return original(self, transcript_path, byte_offset)

    with patch.object(TranscriptReader, "read_incremental", spy):
        setup({HookInputField.TRANSCRIPT_PATH: str(path)}, session)
    return seen


class TestFirstReadStartsAtDaemonStart:
    def test_only_bytes_from_the_first_new_record_are_read(self, tmp_path: Path) -> None:
        path = tmp_path / "t.jsonl"
        entries = [_old(i) for i in range(OLD_RECORD_COUNT)] + [
            _new(i) for i in range(NEW_RECORD_COUNT)
        ]
        offsets = _write(path, entries)

        result = NitpickSetup(started_at=DAEMON_START)(
            {HookInputField.TRANSCRIPT_PATH: str(path)}, "s"
        )

        assert result is not None
        assert [m["uuid"] for m in result["assistant_messages"]] == [
            f"new-{i}" for i in range(NEW_RECORD_COUNT)
        ]
        fresh = NitpickSetup(started_at=DAEMON_START)
        assert _offsets_read(fresh, path) == [offsets[OLD_RECORD_COUNT]]

    def test_a_transcript_entirely_before_the_start_reads_from_its_end(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "t.jsonl"
        _write(path, [_old(i) for i in range(OLD_RECORD_COUNT)])

        setup = NitpickSetup(started_at=DAEMON_START)

        assert _offsets_read(setup, path) == [path.stat().st_size]
        assert _stored_offset(setup) == path.stat().st_size

    def test_a_new_session_after_the_start_is_audited_from_byte_zero(self, tmp_path: Path) -> None:
        path = tmp_path / "t.jsonl"
        _write(path, [_new(i) for i in range(NEW_RECORD_COUNT)])

        result = NitpickSetup(started_at=DAEMON_START)(
            {HookInputField.TRANSCRIPT_PATH: str(path)}, "s"
        )

        assert result is not None
        assert len(result["assistant_messages"]) == NEW_RECORD_COUNT
        assert _offsets_read(NitpickSetup(started_at=DAEMON_START), path) == [0]

    def test_records_without_a_timestamp_after_the_boundary_are_audited(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "t.jsonl"
        _write(path, [_old(0), _new(0), _entry("bare", "no stamp", None), _new(1)])

        result = NitpickSetup(started_at=DAEMON_START)(
            {HookInputField.TRANSCRIPT_PATH: str(path)}, "s"
        )

        assert result is not None
        assert [m["uuid"] for m in result["assistant_messages"]] == ["new-0", "bare", "new-1"]

    def test_a_timestampless_record_does_not_stop_the_backward_scan(self, tmp_path: Path) -> None:
        path = tmp_path / "t.jsonl"
        offsets = _write(path, [_old(0), _entry("bare", "no stamp", None), _new(0)])

        assert _offsets_read(NitpickSetup(started_at=DAEMON_START), path) == [offsets[1]]

    def test_an_unparseable_line_does_not_stop_the_backward_scan(self, tmp_path: Path) -> None:
        path = tmp_path / "t.jsonl"
        lines = [json.dumps(_old(0)), "{not json", json.dumps(_new(0))]
        path.write_text("\n".join(lines) + "\n")
        junk_offset = len(lines[0]) + 1

        assert _offsets_read(NitpickSetup(started_at=DAEMON_START), path) == [junk_offset]

    def test_the_second_call_continues_from_the_stored_offset(self, tmp_path: Path) -> None:
        path = tmp_path / "t.jsonl"
        _write(path, [_old(0), _new(0)])
        setup = NitpickSetup(started_at=DAEMON_START)
        _offsets_read(setup, path)
        stored = _stored_offset(setup)
        with path.open("a") as handle:
            handle.write(json.dumps(_new(1)) + "\n")

        assert _offsets_read(setup, path) == [stored]

    def test_a_missing_transcript_is_not_an_error(self, tmp_path: Path) -> None:
        setup = NitpickSetup(started_at=DAEMON_START)

        assert setup({HookInputField.TRANSCRIPT_PATH: str(tmp_path / "none.jsonl")}, "s") is None


class TestFirstReadMemory:
    def test_pre_start_records_are_never_parsed_whole(self, tmp_path: Path) -> None:
        path = tmp_path / "t.jsonl"
        text = "x" * MEMORY_TEST_RECORD_TEXT_BYTES
        old_when = DAEMON_START - timedelta(hours=2)
        per_record = len(json.dumps(_entry("old-0", text, old_when))) + 1
        count = MEMORY_TEST_OLD_BYTES // per_record + 1
        _write(path, [_entry(f"old-{i}", text, old_when) for i in range(count)] + [_new(0)])
        assert path.stat().st_size > MEMORY_TEST_OLD_BYTES

        setup = NitpickSetup(started_at=DAEMON_START)
        tracemalloc.start()
        try:
            result = setup({HookInputField.TRANSCRIPT_PATH: str(path)}, "s")
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()

        assert result is not None
        assert [m["uuid"] for m in result["assistant_messages"]] == ["new-0"]
        assert peak < MEMORY_TEST_PEAK_BOUND_BYTES


class TestFirstReadIsSerialised:
    def test_two_concurrent_first_fires_scan_once(self, tmp_path: Path) -> None:
        path = tmp_path / "t.jsonl"
        _write(path, [_old(0), _new(0)])
        setup = NitpickSetup(started_at=DAEMON_START)
        scans: list[str] = []
        original = NitpickSetup._first_offset_at_or_after_start

        def counting(self: NitpickSetup, transcript_path: str) -> int:
            scans.append(transcript_path)
            return original(self, transcript_path)

        barrier = threading.Barrier(2)

        def fire() -> None:
            barrier.wait()
            setup({HookInputField.TRANSCRIPT_PATH: str(path)}, "s")

        with patch.object(NitpickSetup, "_first_offset_at_or_after_start", counting):
            threads = [threading.Thread(target=fire) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()

        assert len(scans) == 1

    def test_a_slow_first_read_in_one_session_does_not_block_another_session(
        self, tmp_path: Path
    ) -> None:
        path_a = tmp_path / "a.jsonl"
        path_b = tmp_path / "b.jsonl"
        _write(path_a, [_old(0), _new(0)])
        _write(path_b, [_old(0), _new(1)])
        setup = NitpickSetup(started_at=DAEMON_START)
        a_inside = threading.Event()
        release_a = threading.Event()
        original = TranscriptReader.read_incremental

        def gated(self: TranscriptReader, transcript_path: str, byte_offset: int) -> Any:
            if transcript_path == str(path_a):
                a_inside.set()
                assert release_a.wait(timeout=BLOCK_TIMEOUT_SECONDS)
            return original(self, transcript_path, byte_offset)

        results: dict[str, Any] = {}

        def fire(name: str, path: Path) -> None:
            results[name] = setup({HookInputField.TRANSCRIPT_PATH: str(path)}, name)

        with patch.object(TranscriptReader, "read_incremental", gated):
            thread_a = threading.Thread(target=fire, args=("a", path_a))
            thread_b = threading.Thread(target=fire, args=("b", path_b))
            thread_a.start()
            assert a_inside.wait(timeout=BLOCK_TIMEOUT_SECONDS)
            thread_b.start()
            thread_b.join(timeout=BLOCK_TIMEOUT_SECONDS)
            b_finished = not thread_b.is_alive()
            release_a.set()
            thread_a.join(timeout=BLOCK_TIMEOUT_SECONDS)

        assert b_finished, "session B waited on session A's first read"
        assert results["b"] is not None
        assert results["a"] is not None


class TestNewSessionSkipsTheBackwardScan:
    def test_a_first_record_after_the_start_returns_zero_without_scanning(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "t.jsonl"
        _write(path, [_new(i) for i in range(NEW_RECORD_COUNT)])
        setup = NitpickSetup(started_at=DAEMON_START)

        with patch("claude_code_hooks_daemon.pseudo_events.nitpick.ReverseLines") as scan:
            offset = setup._first_offset_at_or_after_start(str(path))

        assert offset == 0
        scan.assert_not_called()

    def test_a_first_record_before_the_start_still_scans(self, tmp_path: Path) -> None:
        path = tmp_path / "t.jsonl"
        offsets = _write(path, [_old(0), _new(0)])
        setup = NitpickSetup(started_at=DAEMON_START)

        assert setup._first_offset_at_or_after_start(str(path)) == offsets[1]


class TestLineShapes:
    def test_crlf_line_endings_keep_exact_offsets(self, tmp_path: Path) -> None:
        path = tmp_path / "t.jsonl"
        lines = [json.dumps(_old(0)), json.dumps(_old(1)), json.dumps(_new(0))]
        path.write_bytes(b"\r\n".join(line.encode() for line in lines) + b"\r\n")
        boundary = sum(len(line) + 2 for line in lines[:2])

        setup = NitpickSetup(started_at=DAEMON_START)

        assert setup._first_offset_at_or_after_start(str(path)) == boundary
        result = setup({HookInputField.TRANSCRIPT_PATH: str(path)}, "s")
        assert result is not None
        assert [m["uuid"] for m in result["assistant_messages"]] == ["new-0"]

    def test_a_timestamp_equal_to_the_start_is_audited(self, tmp_path: Path) -> None:
        path = tmp_path / "t.jsonl"
        exact = _entry("exact", "at the start", DAEMON_START)
        offsets = _write(path, [_old(0), exact, _new(0)])

        setup = NitpickSetup(started_at=DAEMON_START)

        assert setup._first_offset_at_or_after_start(str(path)) == offsets[1]
        result = setup({HookInputField.TRANSCRIPT_PATH: str(path)}, "s")
        assert result is not None
        assert [m["uuid"] for m in result["assistant_messages"]] == ["exact", "new-0"]

    def test_an_unterminated_last_line_is_audited(self, tmp_path: Path) -> None:
        path = tmp_path / "t.jsonl"
        first = json.dumps(_old(0))
        path.write_text(first + "\n" + json.dumps(_new(0)))
        setup = NitpickSetup(started_at=DAEMON_START)

        assert setup._first_offset_at_or_after_start(str(path)) == len(first) + 1
        result = setup({HookInputField.TRANSCRIPT_PATH: str(path)}, "s")
        assert result is not None
        assert [m["uuid"] for m in result["assistant_messages"]] == ["new-0"]
