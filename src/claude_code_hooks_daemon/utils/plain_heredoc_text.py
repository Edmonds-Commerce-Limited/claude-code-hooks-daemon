"""An unquoted heredoc that expands nothing, written with a quoted delimiter (GitHub #842).

``cat > b <<EOF`` whose body holds no expansion hands on the same bytes as ``<<'EOF'`` with the
body's escapes resolved. A guard that knows the quoted form can then judge both alike, and the
rewrite clears nothing the quoted form would not.

It is made only where both forms are the same to bash. A body with an expansion, a joined line
or no closing line is kept as written, and so is every heredoc of a command with a backtick
outside the bodies, since text in backticks loses a level of backslashes first.
"""

from __future__ import annotations

import re
from typing import Final

from claude_code_hooks_daemon.utils.heredoc_operators import Heredoc, scan_heredocs

_OPERATOR: Final = "<<"
_BACKTICK: Final = "`"
_PLAIN_DELIMITER: Final = re.compile(r"\w+")
#: One piece of a body that expands nothing; ``escaped`` is what a backslash is dropped before.
_LITERAL_PIECE: Final = re.compile(r"\\(?P<escaped>[$`\\])|\\(?!\n)|\$(?=\s|\Z)|[^\\$`]+")


def _literal_body(body: str) -> str | None:
    """The bytes bash hands on for ``body``, or ``None`` when it expands or joins something."""
    pieces: list[str] = []
    index = 0
    while index < len(body):
        piece = _LITERAL_PIECE.match(body, index)
        if piece is None:
            return None
        pieces.append(piece.group("escaped") or piece.group())
        index = piece.end()
    return "".join(pieces)


def _backtick_outside(command: str, heredocs: list[Heredoc]) -> bool:
    """Whether ``command`` holds a backtick that is in no heredoc body."""
    index = 0
    for heredoc in heredocs:
        if _BACKTICK in command[index : heredoc.body_start]:
            return True
        index = max(index, heredoc.closer_end)
    return _BACKTICK in command[index:]


def with_plain_heredocs_quoted(command: str) -> str:
    """``command`` with each heredoc that expands nothing in its quoted form."""
    if _OPERATOR not in command:
        return command
    scan = scan_heredocs(command)
    heredocs = sorted(scan.heredocs, key=lambda heredoc: heredoc.body_start)
    if scan.stopped_at is not None or _backtick_outside(command, heredocs):
        return command
    changes: list[tuple[int, int, str]] = []
    for heredoc in heredocs:
        operator = heredoc.operator
        written = command[operator.start : operator.end]
        if (
            operator.quoted
            or not heredoc.terminated
            or _PLAIN_DELIMITER.fullmatch(operator.delimiter) is None
            or not written.endswith(operator.delimiter)
        ):
            continue
        body = _literal_body(command[heredoc.body_start : heredoc.closer_start])
        if body is None:
            continue
        opening = written.removesuffix(operator.delimiter)
        changes.append((operator.start, operator.end, f"{opening}'{operator.delimiter}'"))
        changes.append((heredoc.body_start, heredoc.closer_start, body))
    pieces: list[str] = []
    index = 0
    for start, end, text in sorted(changes):
        if start < index:
            return command
        pieces += [command[index:start], text]
        index = end
    return "".join([*pieces, command[index:]])
