"""Bounded-memory line streaming for Claude Code transcripts (Plan 00648 Task 2.3).

A transcript is append-only JSONL that reaches hundreds of MB. Reading a byte
range with one ``handle.read()`` and then ``split``-ting it holds the range
three times over (bytes, decoded text, list of lines). These streamers hold
one chunk plus the unfinished line instead, so the peak is bounded by the
largest single line plus a constant, whatever the range.

* :func:`iter_lines` walks a byte range forward.
* :class:`ReverseLines` walks a byte range backward, newest line first.
* :func:`iter_tail_lines` is the forward walk of the last ``max_bytes``, with
  the cut first line dropped.

Lines are raw bytes without the ``\\n``; a CRLF file keeps its ``\\r`` on the
line, as ``bytes.split(b"\\n")`` does, and the JSON parsers read past it.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import IO, Any, Final

#: How much is read per ``read`` call; the constant of the memory bound.
CHUNK_BYTES: Final[int] = 64 * 1024

_NEWLINE: Final[bytes] = b"\n"


def is_virtual_entry(entry: Mapping[str, Any]) -> bool:
    """Whether a transcript entry is a Code Mode inner-call entry (`isVirtual: true`).

    A `REPL` script's inner calls are recorded as an assistant entry holding the
    `tool_use` (`madeBy: "other"`, id `repl_<uuid>`) and a user entry holding
    the `tool_result` (`turnCompanion: true`). The model wrote neither, and no
    user typed the second, so a turn, a "last assistant message" or a "latest
    tool result" must not be read from them.
    """
    return entry.get("isVirtual") is True


@dataclass(frozen=True, slots=True)
class RawLine:
    """One transcript line: its byte offset, its bytes, and whether a newline ended it."""

    offset: int
    data: bytes
    terminated: bool


def iter_lines(
    handle: IO[bytes], start: int, end: int, *, chunk_bytes: int = CHUNK_BYTES
) -> Iterator[RawLine]:
    """The lines of bytes ``[start, end)`` of ``handle``, oldest first.

    Only the last line can be unterminated (the range ended inside it); an
    empty remainder after the final newline is not a line.
    """
    handle.seek(start)
    position = start
    offset = start
    carry: list[bytes] = []
    while position < end:
        chunk = handle.read(min(max(1, chunk_bytes), end - position))
        if not chunk:
            break
        position += len(chunk)
        if _NEWLINE not in chunk:
            carry.append(chunk)
            continue
        pieces = chunk.split(_NEWLINE)
        pieces[0] = b"".join([*carry, pieces[0]])
        carry = [pieces.pop()]
        for piece in pieces:
            yield RawLine(offset=offset, data=piece, terminated=True)
            offset += len(piece) + 1
    rest = b"".join(carry)
    if rest:
        yield RawLine(offset=offset, data=rest, terminated=False)


def iter_tail_lines(
    handle: IO[bytes], size: int, max_bytes: int, *, chunk_bytes: int = CHUNK_BYTES
) -> Iterator[RawLine]:
    """The lines of the last ``max_bytes`` of a ``size``-byte file, cut first line dropped.

    A window opening after the file start lands inside a record, so its first
    line is dropped whether or not the cut happened to fall on a boundary.
    """
    start = max(0, size - max_bytes)
    lines = iter_lines(handle, start, size, chunk_bytes=chunk_bytes)
    if start > 0:
        next(lines, None)
    yield from lines


class ReverseLines:
    """The lines of bytes ``[floor, end)`` of ``handle``, newest first.

    Equivalent to ``reversed(window.split(b"\\n"))``, except that when ``floor``
    is past the file start the window's first line (a fragment cut by the
    window) is dropped. ``reached_start`` says whether the window starts at
    byte 0; that is fixed at construction and does not depend on iterating.
    """

    def __init__(
        self, handle: IO[bytes], end: int, floor: int = 0, *, chunk_bytes: int = CHUNK_BYTES
    ) -> None:
        self._handle = handle
        self._end = end
        self._floor = max(0, floor)
        self._chunk_bytes = max(1, chunk_bytes)

    @property
    def reached_start(self) -> bool:
        """True when the window starts at byte 0, as fixed at construction."""
        return self._floor == 0

    def __iter__(self) -> Iterator[bytes]:
        position = self._end
        carry: list[bytes] = []
        while position > self._floor:
            step = min(self._chunk_bytes, position - self._floor)
            position -= step
            self._handle.seek(position)
            chunk = self._handle.read(step)
            if _NEWLINE not in chunk:
                carry.insert(0, chunk)
                continue
            pieces = chunk.split(_NEWLINE)
            pieces[-1] = b"".join([pieces[-1], *carry])
            carry = [pieces.pop(0)]
            yield from reversed(pieces)
        if self._floor == 0:
            yield b"".join(carry)
