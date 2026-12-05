"""The transcript readers answer as before and hold a bounded peak (Plan 00648 Task 2.3)."""

from __future__ import annotations

import json
import tracemalloc
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from claude_code_hooks_daemon.core.goal_loop import read_new_lines
from claude_code_hooks_daemon.core.transcript_reader import TranscriptReader
from claude_code_hooks_daemon.utils.human_presence import human_prompt_within
from claude_code_hooks_daemon.utils.model_fallback_records import scan_transcript_tail
from claude_code_hooks_daemon.utils.stop_hook_helpers import has_recent_stop_hook_block
from claude_code_hooks_daemon.utils.transcript_spend import TranscriptSpendCache
from claude_code_hooks_daemon.utils.transcript_tail import read_tail

#: A peak every streamed reader must stay under, whatever the transcript size.
PEAK_LIMIT_BYTES = 2_000_000

NOW = datetime(2026, 9, 30, 12, 0, 0, tzinfo=UTC).timestamp()


def _assistant(index: int, pad: int = 200) -> str:
    return json.dumps(
        {
            "type": "assistant",
            "requestId": f"req_{index % 50}",
            "message": {
                "role": "assistant",
                "model": "claude-opus-5-5",
                "content": [{"type": "text", "text": "p" * pad}],
                "usage": {
                    "input_tokens": 1,
                    "cache_read_input_tokens": 100,
                    "cache_creation_input_tokens": 0,
                    "output_tokens": 5,
                },
                "stop_reason": "end_turn",
            },
        }
    )


def _human(seconds_ago: float = 60.0) -> str:
    stamp = datetime.fromtimestamp(NOW - seconds_ago, tz=UTC).isoformat().replace("+00:00", "Z")
    return json.dumps(
        {
            "type": "user",
            "sessionId": "s1",
            "timestamp": stamp,
            "origin": {"kind": "human"},
            "message": {"role": "user", "content": "please carry on"},
        }
    )


def _big_transcript(path: Path, megabytes: int) -> Path:
    """A transcript of about ``megabytes`` MB: assistant records, a human prompt near the end."""
    with path.open("w", encoding="utf-8") as out:
        written = 0
        index = 0
        while written < megabytes * 1_000_000:
            line = _assistant(index) + "\n"
            out.write(line)
            written += len(line)
            index += 1
        out.write(_human() + "\n")
        out.write('{"type": "user", "partial')
    return path


def _peak(work: Callable[[], Any]) -> int:
    tracemalloc.start()
    try:
        work()
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


class TestSpendEquivalence:
    def test_partial_trailing_line_is_left_for_the_next_read(self, tmp_path: Path) -> None:
        path = tmp_path / "t.jsonl"
        path.write_text(_assistant(1) + "\n" + _assistant(2) + "\n" + _assistant(3)[:40])
        cache = TranscriptSpendCache(None)
        assert cache.totals(path).requests == 2
        complete = len((_assistant(1) + "\n" + _assistant(2) + "\n").encode())
        assert cache.offset_of(path) == complete
        with path.open("a") as handle:
            handle.write(_assistant(3)[40:] + "\n")
        assert cache.totals(path).requests == 3

    def test_crlf_lines_are_counted_with_their_carriage_return(self, tmp_path: Path) -> None:
        path = tmp_path / "t.jsonl"
        content = _assistant(1) + "\r\n" + _assistant(2) + "\r\n"
        path.write_bytes(content.encode())
        cache = TranscriptSpendCache(None)
        assert cache.totals(path).requests == 2
        assert cache.offset_of(path) == len(content.encode())

    def test_empty_file(self, tmp_path: Path) -> None:
        path = tmp_path / "t.jsonl"
        path.write_bytes(b"")
        cache = TranscriptSpendCache(None)
        assert cache.totals(path).requests == 0
        assert cache.offset_of(path) == 0

    def test_single_huge_line(self, tmp_path: Path) -> None:
        path = tmp_path / "t.jsonl"
        line = _assistant(1, pad=3_000_000) + "\n"
        path.write_text(line)
        cache = TranscriptSpendCache(None)
        assert cache.totals(path).requests == 1
        assert cache.offset_of(path) == len(line.encode())


class TestTailReaderEquivalence:
    def test_transcript_reader_tail_drops_the_cut_fragment_and_keeps_a_partial_last(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "t.jsonl"
        lines = [_assistant(i) for i in range(50)]
        path.write_text("\n".join(lines))  # no trailing newline: the last line is "partial"
        reader = TranscriptReader()
        reader.load_tail(str(path), max_bytes=len(lines[-1]) + len(lines[-2]) + 5)
        # The window opens inside the third-from-last line (dropped); the last, unterminated
        # but complete, line is ingested as it always was.
        assert len(reader.get_messages()) == 2

    def test_transcript_reader_tail_of_an_empty_file_is_loaded_and_empty(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "t.jsonl"
        path.write_bytes(b"")
        reader = TranscriptReader()
        reader.load_tail(str(path))
        assert reader.is_loaded() and reader.get_messages() == []

    def test_human_prompt_found_through_a_partial_last_line_and_crlf(self, tmp_path: Path) -> None:
        path = tmp_path / "t.jsonl"
        path.write_bytes((_human(30.0) + "\r\n" + '{"type": "user", "part').encode())
        assert human_prompt_within(path, "s1", NOW, 1800.0) is True

    def test_human_prompt_of_an_empty_file_is_absent(self, tmp_path: Path) -> None:
        path = tmp_path / "t.jsonl"
        path.write_bytes(b"")
        assert human_prompt_within(path, "s1", NOW, 1800.0) is False

    def test_human_prompt_behind_a_huge_line_is_found(self, tmp_path: Path) -> None:
        path = tmp_path / "t.jsonl"
        path.write_text(_human(30.0) + "\n" + _assistant(1, pad=400_000) + "\n")
        assert human_prompt_within(path, "s1", NOW, 1800.0) is True

    def test_goal_loop_lines_drop_carriage_returns_and_hold_back_a_partial_line(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "t.jsonl"
        path.write_bytes(b"a\r\nbb\r\nccc")
        lines, checkpoint = read_new_lines(path, None, tail_bytes=1024)
        assert lines == ["a", "bb"]
        assert checkpoint.offset == len(b"a\r\nbb\r\n")

    def test_stop_hook_tail_is_the_last_lookback_lines(self, tmp_path: Path) -> None:
        path = tmp_path / "t.jsonl"
        marker = json.dumps(
            {
                "type": "attachment",
                "attachment": {"type": "hook_blocking_error"},
                "hookEvent": "Stop",
            }
        )
        path.write_text(
            marker + "\n" + "\n".join(_assistant(i) for i in range(30)) + "\n", encoding="utf-8"
        )
        assert has_recent_stop_hook_block(str(path), lookback=5) is False

    def test_read_tail_of_an_empty_file_is_a_fresh_agent(self, tmp_path: Path) -> None:
        path = tmp_path / "t.jsonl"
        path.write_bytes(b"")
        assert read_tail(path) is None

    def test_scan_of_a_file_with_no_complete_line_in_the_window_finds_nothing(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "t.jsonl"
        path.write_text("x" * 5000)
        assert scan_transcript_tail(path, max_bytes=100) is None


class TestBoundedPeak:
    def test_spend_first_read_of_a_large_transcript(self, tmp_path: Path) -> None:
        path = _big_transcript(tmp_path / "t.jsonl", 16)
        cache = TranscriptSpendCache(None)
        peak = _peak(lambda: cache.totals(path))
        # Request ids repeat in this fixture, so the per-request state stays tiny.
        assert cache.totals(path).requests == 50
        assert cache.offset_of(path) > 15_000_000
        assert peak < PEAK_LIMIT_BYTES

    def test_tail_readers_of_a_large_transcript(self, tmp_path: Path) -> None:
        path = _big_transcript(tmp_path / "t.jsonl", 8)
        assert _peak(lambda: human_prompt_within(path, "s1", NOW, 1800.0)) < PEAK_LIMIT_BYTES
        assert _peak(lambda: scan_transcript_tail(path)) < PEAK_LIMIT_BYTES
        assert _peak(lambda: has_recent_stop_hook_block(str(path))) < PEAK_LIMIT_BYTES
        assert _peak(lambda: read_new_lines(path, None, tail_bytes=1_048_576)) < PEAK_LIMIT_BYTES
        assert _peak(lambda: read_tail(path)) < PEAK_LIMIT_BYTES
