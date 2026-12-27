"""An unquoted heredoc that expands nothing, written with a quoted delimiter (GitHub #842).

``cat > b <<EOF`` whose body holds no expansion hands on the same bytes as ``<<'EOF'`` with the
body's escapes resolved. A guard that knows the quoted form can then judge both alike, and the
rewrite clears nothing the quoted form would not.

It is made only where both forms are the same to bash. A body with an expansion, a joined line
or no closing line is kept as written, and so is every heredoc of a command with a backtick
outside the bodies, since text in backticks loses a level of backslashes first.

A body that fills in plain variables is not the same in both forms. Where the command only
stores or prints it, the guard still reads it better as the text it becomes: ``\\$*`` in it is the
parameter ``$*`` of the script that is written, and no shell expands a file pattern in it.
"""

from __future__ import annotations

import re
from typing import Final

from claude_code_hooks_daemon.utils.heredoc_operators import Heredoc, scan_heredocs
from claude_code_hooks_daemon.utils.shell_segmentation import strip_quoted_heredoc_bodies

_OPERATOR: Final = "<<"
_BACKTICK: Final = "`"
_QUOTE: Final = "'"
_PLAIN_DELIMITER: Final = re.compile(r"\w+")
#: One piece of a body that expands nothing; ``escaped`` is what a backslash is dropped before.
_LITERAL_PIECE: Final = re.compile(r"\\(?P<escaped>[$`\\])|\\(?!\n)|\$(?=\s|\Z)|[^\\$`]+")
#: The same, where the value of a plain variable may be filled in.
_FILLED_PIECE: Final = re.compile(
    rf"{_LITERAL_PIECE.pattern}|\$(?:[A-Za-z_]\w*|\{{[A-Za-z_]\w*\}}|[0-9@*#?$!-])"
)
#: Stands for a body while its receiver is asked for.
_BODY_MARK: Final = "heredoc-body-{}-mark"
#: What may stand before a text kept in a variable: plain statements without a quote, a comment,
#: a group or a substitution, so that the assignment stands in no other text.
_KEPT_OPENING: Final = re.compile(
    r"(?:[^'\"`\\#<>(){}]*[\n;&|])?[ \t]*(?:(?:export|local|declare|readonly)[ \t]+)?"
    r"(?P<name>[A-Za-z_]\w*)=(?P<quote>\"?)\$\([ \t]*cat[ \t]*"
)
#: How the substitution ends, by the quote it was opened with.
_KEPT_CLOSING: Final[dict[str, re.Pattern[str]]] = {
    quote: re.compile(rf"\s*\){quote}(?=[\s;&|]|\Z)") for quote in ("", '"')
}


def _literal_body(body: str, pieces_of: re.Pattern[str] = _LITERAL_PIECE) -> str | None:
    """The bytes bash hands on for ``body``, or ``None`` when it expands or joins something."""
    pieces: list[str] = []
    index = 0
    while index < len(body):
        piece = pieces_of.match(body, index)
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
    return _quoted(command, _LITERAL_PIECE)


def with_stored_heredocs_quoted(command: str) -> str:
    """``command`` with each heredoc that fills in plain variables in its quoted form, where
    every command the body reaches only stores or prints it."""
    marked = _quoted(command, _FILLED_PIECE, marks=True)
    if marked == command:
        return command
    left = strip_quoted_heredoc_bodies(marked)
    return _quoted(command, _FILLED_PIECE, unless=left)


def _quoted_value(text: str) -> str:
    """``text`` as one quoted word: in plain quotes, or as ``$'...'`` where it holds a quote."""
    if _QUOTE not in text:
        return f"'{text}'"
    escaped = text.replace("\\", "\\\\").replace(_QUOTE, "\\'")
    return f"$'{escaped}'"


def with_kept_heredocs_as_values(command: str) -> str:
    """``command`` with ``x=$(cat <<'EOF' ...)`` written as ``x='...'``, which keeps the same
    value, so the text is judged by what the command does with ``x``."""
    if _OPERATOR not in command:
        return command
    scan = scan_heredocs(command)
    if scan.stopped_at is not None:
        return command
    pieces: list[str] = []
    index = 0
    for heredoc in sorted(scan.heredocs, key=lambda heredoc: heredoc.body_start):
        operator = heredoc.operator
        opening = _KEPT_OPENING.fullmatch(command, index, operator.start)
        if (
            opening is None
            or not operator.quoted
            or operator.strip_tabs
            or not heredoc.terminated
            or heredoc.body_start != operator.end + 1
        ):
            break
        closing = _KEPT_CLOSING[opening.group("quote")].match(command, heredoc.closer_end)
        if closing is None:
            break
        value = _quoted_value(heredoc.body(command).rstrip("\n"))
        pieces.append(f"{command[index : opening.end('name')]}={value}")
        index = closing.end()
    return "".join([*pieces, command[index:]])


def _quoted(
    command: str, pieces_of: re.Pattern[str], *, marks: bool = False, unless: str = ""
) -> str:
    """``command`` with each heredoc whose body is made of ``pieces_of`` in its quoted form.

    With ``marks`` its body is a mark; a heredoc whose mark ``unless`` holds is kept.
    """
    if _OPERATOR not in command:
        return command
    scan = scan_heredocs(command)
    heredocs = sorted(scan.heredocs, key=lambda heredoc: heredoc.body_start)
    if scan.stopped_at is not None or _backtick_outside(command, heredocs):
        return command
    changes: list[tuple[int, int, str]] = []
    for number, heredoc in enumerate(heredocs):
        operator = heredoc.operator
        mark = _BODY_MARK.format(number)
        written = command[operator.start : operator.end]
        if (
            operator.quoted
            or not heredoc.terminated
            or _PLAIN_DELIMITER.fullmatch(operator.delimiter) is None
            or not written.endswith(operator.delimiter)
        ):
            continue
        body = _literal_body(command[heredoc.body_start : heredoc.closer_start], pieces_of)
        if body is None or mark in unless:
            continue
        if marks:
            body = f"{mark}\n"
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
