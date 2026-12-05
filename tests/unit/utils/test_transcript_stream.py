"""Tests for the bounded-memory transcript line streamers (Plan 00648 Task 2.3)."""

from __future__ import annotations

import tracemalloc
from pathlib import Path

import pytest

from claude_code_hooks_daemon.utils.transcript_stream import (
    RawLine,
    ReverseLines,
    iter_lines,
    iter_tail_lines,
)

NEWLINE = b"\n"

#: Fixtures every equivalence test runs over: (id, bytes).
CONTENTS: list[tuple[str, bytes]] = [
    ("empty", b""),
    ("one-line-terminated", b"alpha\n"),
    ("one-line-partial", b"alpha"),
    ("several", b"a\nbb\nccc\n"),
    ("partial-trailing", b"a\nbb\nccc"),
    ("crlf", b"a\r\nbb\r\nccc\r\n"),
    ("blank-lines", b"a\n\n\nb\n"),
    ("single-huge-line", b"x" * 300_000 + b"\n"),
    ("single-huge-partial", b"y" * 300_000),
]


def _write(tmp_path: Path, content: bytes) -> Path:
    path = tmp_path / "t.jsonl"
    path.write_bytes(content)
    return path


def _reference_forward(content: bytes, start: int, end: int) -> list[RawLine]:
    """The whole-buffer shape the streamers replace."""
    window = content[start:end]
    lines: list[RawLine] = []
    offset = start
    pieces = window.split(NEWLINE)
    for index, piece in enumerate(pieces):
        terminated = index < len(pieces) - 1
        if not terminated and not piece:
            break
        lines.append(RawLine(offset=offset, data=piece, terminated=terminated))
        offset += len(piece) + 1
    return lines


@pytest.mark.parametrize(("name", "content"), CONTENTS, ids=[c[0] for c in CONTENTS])
@pytest.mark.parametrize("chunk", [1, 7, 64, 1 << 16])
class TestEquivalence:
    def test_forward_matches_whole_buffer(
        self, tmp_path: Path, name: str, content: bytes, chunk: int
    ) -> None:
        if chunk == 1 and len(content) > 1000:
            pytest.skip("one-byte chunks over a huge line only slow the suite")
        path = _write(tmp_path, content)
        with path.open("rb") as handle:
            got = list(iter_lines(handle, 0, len(content), chunk_bytes=chunk))
        assert got == _reference_forward(content, 0, len(content))

    def test_reverse_matches_reversed_split(
        self, tmp_path: Path, name: str, content: bytes, chunk: int
    ) -> None:
        if chunk == 1 and len(content) > 1000:
            pytest.skip("one-byte chunks over a huge line only slow the suite")
        path = _write(tmp_path, content)
        with path.open("rb") as handle:
            reverse = ReverseLines(handle, len(content), 0, chunk_bytes=chunk)
            got = list(reverse)
        assert got == list(reversed(content.split(NEWLINE)))
        assert reverse.reached_start is True

    def test_reverse_floor_drops_the_cut_leading_fragment(
        self, tmp_path: Path, name: str, content: bytes, chunk: int
    ) -> None:
        if chunk == 1 and len(content) > 1000:
            pytest.skip("one-byte chunks over a huge line only slow the suite")
        floor = len(content) // 2
        path = _write(tmp_path, content)
        with path.open("rb") as handle:
            reverse = ReverseLines(handle, len(content), floor, chunk_bytes=chunk)
            got = list(reverse)
        expected = list(reversed(content[floor:].split(NEWLINE)))
        if floor > 0:
            expected = expected[:-1]
        assert got == expected
        assert reverse.reached_start is (floor == 0)


class TestForwardWindow:
    def test_start_offsets_are_exact(self, tmp_path: Path) -> None:
        content = b"aa\nbbb\ncccc\n"
        path = _write(tmp_path, content)
        with path.open("rb") as handle:
            got = list(iter_lines(handle, 3, len(content), chunk_bytes=2))
        assert [(line.offset, line.data) for line in got] == [(3, b"bbb"), (7, b"cccc")]
        assert all(line.terminated for line in got)

    def test_end_bounds_the_read(self, tmp_path: Path) -> None:
        content = b"aa\nbbb\ncccc\n"
        path = _write(tmp_path, content)
        with path.open("rb") as handle:
            got = list(iter_lines(handle, 0, 5, chunk_bytes=2))
        assert got == [
            RawLine(offset=0, data=b"aa", terminated=True),
            RawLine(offset=3, data=b"bb", terminated=False),
        ]

    def test_tail_lines_drop_the_cut_first_line(self, tmp_path: Path) -> None:
        content = b"first\nsecond\nthird\n"
        path = _write(tmp_path, content)
        with path.open("rb") as handle:
            got = list(iter_tail_lines(handle, len(content), 10))
        assert [line.data for line in got] == [b"third"]

    def test_tail_lines_of_a_small_file_keep_every_line(self, tmp_path: Path) -> None:
        content = b"first\nsecond\n"
        path = _write(tmp_path, content)
        with path.open("rb") as handle:
            got = list(iter_tail_lines(handle, len(content), 1000))
        assert [line.data for line in got] == [b"first", b"second"]


class TestBoundedMemory:
    def test_streaming_a_large_file_holds_a_constant(self, tmp_path: Path) -> None:
        line = b'{"type":"user","pad":"' + b"z" * 200 + b'"}\n'
        path = tmp_path / "big.jsonl"
        with path.open("wb") as handle:
            for _ in range(40_000):  # about 8 MB
                handle.write(line)
        size = path.stat().st_size
        assert size > 8_000_000
        tracemalloc.start()
        try:
            with path.open("rb") as handle:
                forward = sum(1 for _ in iter_lines(handle, 0, size))
                backward = sum(1 for _ in ReverseLines(handle, size, 0))
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        assert forward == 40_000
        assert backward == 40_001
        assert peak < 1_000_000
