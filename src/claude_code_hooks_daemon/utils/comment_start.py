"""Which ``#`` at a word's start is text to bash, not a comment (GitHub #984, #1171).

A reader that skips comments skips what stands behind one. Inside an expansion
(``${x% #*}``), arithmetic, a test (``[[ $a =~ (#|b) ]]``) or a pattern group (``@(#|b)``) the
sign is text, and what follows on the line runs. Where only a comment could hide the end of such
a construct the sign is called text too: a guard then reads more, never less.
"""

from __future__ import annotations

from typing import Final

from claude_code_hooks_daemon.utils.heredoc_operators import (
    COMMENT_PRECEDERS,
    scan_heredocs,
    substitution_end,
)

_NONE: Final[frozenset[int]] = frozenset()
_EXPANSION: Final = "${"
_TEST: Final = "[["
_ARITHMETIC: Final = "(("
#: The signs before the ``(`` of a pattern group.
_PATTERN_SIGNS: Final = "@?*+!"
#: The signs before the ``(`` of a substitution, whose ``)`` ends no word.
_SUBSTITUTION_SIGNS: Final = "$<>"
#: The signs that are plain characters in the body of an unquoted here-document.
_BODY_TEXT: Final = str.maketrans("'\"#", "xxx")


def with_plain_bodies(text: str) -> str:
    """``text``, as long as before, with a letter for each quote and ``#`` in an unquoted body.

    Bash reads such a body for expansions only: ``it's`` in it opens no quote (GitHub #982).
    """
    if "<<" not in text:
        return text
    parts: list[str] = []
    copied = 0
    for heredoc in scan_heredocs(text).heredocs:
        if heredoc.operator.quoted or heredoc.body_start < copied:
            continue
        parts.append(text[copied : heredoc.body_start])
        parts.append(text[heredoc.body_start : heredoc.closer_start].translate(_BODY_TEXT))
        copied = heredoc.closer_start
    parts.append(text[copied:])
    return "".join(parts)


def with_body_quotes_closed(text: str) -> str:
    """``text`` with each quote that an unquoted here-document's body leaves open closed there.

    The quote is closed on a line of its own before the end word, so it hides what follows it
    in the body, which a shell fed that body would not run either, and nothing after the body.
    """
    if "<<" not in text:
        return text
    parts: list[str] = []
    copied = 0
    for heredoc in scan_heredocs(text).heredocs:
        if heredoc.operator.quoted or not heredoc.terminated or heredoc.body_start < copied:
            continue
        sign = _open_quote(text, heredoc.body_start, heredoc.closer_start)
        if sign:
            parts.extend((text[copied : heredoc.closer_start], sign, "\n"))
            copied = heredoc.closer_start
    parts.append(text[copied:])
    return "".join(parts)


def _open_quote(text: str, start: int, end: int) -> str:
    """The quote sign still open at ``end`` when ``start`` to ``end`` is read as shell text."""
    sign = ""
    index = start
    while index < end:
        char = text[index]
        if char == "\\" and sign != "'":
            index += 2
            continue
        if sign != "'" and text.startswith("$(", index):
            closed = substitution_end(text, index + 1)
            if closed is None:
                break
            index = closed
            continue
        if char in "'\"" and sign in ("", char):
            sign = "" if sign else char
        index += 1
    return sign


def hashes_that_are_text(text: str) -> frozenset[int]:
    """Offsets of each ``#`` that starts no comment though a sign that ends words is before it.

    It stands inside a construct in which it is text, or is joined to its word: the sign is
    escaped (``a\\ #b``), or closes a part of the word (``$(a)#b``).
    """
    if "#" not in text or not any(sign in text for sign in (_EXPANSION, _TEST, "(", "\\")):
        return _NONE
    text = with_plain_bodies(text)
    found: set[int] = set()
    length = len(text)
    index = 0
    escaped = -1
    # Where the last bracket that closes a part of a word ended, and for each open one
    # whether it is of that kind.
    closed = -1
    parts: list[bool] = []
    # Up to here no construct of that kind closes, so none is looked for again.
    open_until = dict.fromkeys((_EXPANSION, _TEST, _ARITHMETIC, _PATTERN_SIGNS), 0)
    in_double = False
    while index < length:
        char = text[index]
        if char == "\\":
            index = escaped = index + 2
            continue
        starts_word = index == 0 or (index != escaped and text[index - 1] in COMMENT_PRECEDERS)
        kind = ""
        if char == '"':
            in_double = not in_double
        elif text.startswith(_EXPANSION, index):
            kind = _EXPANSION
        elif in_double:
            pass
        elif char == "'":
            index = text.find("'", index + 1)
            if index < 0:
                break
        elif char == "#" and index in (escaped, closed) and not _starts_line_anew(text, index):
            found.add(index)
        elif char == "#" and starts_word:
            index = _line_end(text, index)
            continue
        elif (
            text.startswith(_TEST, index) and starts_word and text[index + 2 : index + 3].isspace()
        ):
            kind = _TEST
        elif text.startswith(_ARITHMETIC, index):
            kind = _ARITHMETIC
        elif char in _PATTERN_SIGNS and text.startswith("(", index + 1):
            kind = _PATTERN_SIGNS
        if kind and index >= open_until[kind]:
            end = _end(text, index, kind, in_double=in_double)
            if end is None:
                open_until[kind] = length if kind == _EXPANSION else _line_end(text, index)
            else:
                found.update(at for at in range(index, end) if text[at] == "#")
                if kind == _PATTERN_SIGNS or (kind == _ARITHMETIC and _joins(text, index, escaped)):
                    closed = end
                index = end
                continue
        if char == "(" and not in_double:
            parts.append(_joins(text, index, escaped))
        elif char == ")" and not in_double and parts and parts.pop():
            closed = index + 1
        index += 1
    return frozenset(found)


def _starts_line_anew(text: str, index: int) -> bool:
    """Whether ``index`` follows a line continuation that no word runs into (``a \\``, break)."""
    return text[index - 1] == "\n" and (
        index < 3 or text[index - 3] in COMMENT_PRECEDERS or text[index - 3] == "\\"
    )


def _joins(text: str, index: int, escaped: int) -> bool:
    """Whether the ``(`` at ``index`` opens a part of a word; ``escaped`` as in the caller."""
    before = text[index - 1 : index]
    return index != escaped and before != "" and before in _SUBSTITUTION_SIGNS + _PATTERN_SIGNS


def _line_end(text: str, index: int) -> int:
    end = text.find("\n", index)
    return len(text) if end < 0 else end


def _end(text: str, start: int, kind: str, *, in_double: bool) -> int | None:
    """Offset past the construct that opens at ``start``, or None when it is not closed."""
    if kind == _EXPANSION:
        return _expansion_end(text, start, in_double=in_double)
    line_end = _line_end(text, start)
    if kind == _PATTERN_SIGNS:
        return _brackets_end(text, start + 1, line_end)
    if kind == _TEST:
        return _test_end(text, start + 2, line_end)
    balanced = _brackets_end(text, start, line_end)
    if balanced is not None:
        return balanced
    closed = text.find("))", start + 2, line_end)
    return None if closed < 0 else closed + 2


def _brackets_end(text: str, start: int, line_end: int) -> int | None:
    """Offset past the ``)`` that matches the ``(`` at ``start``, or None on this line."""
    depth = 0
    for index in range(start, line_end):
        depth += {"(": 1, ")": -1}.get(text[index], 0)
        if depth == 0:
            return index + 1
    return None


def _test_end(text: str, start: int, line_end: int) -> int | None:
    """Offset past the ``]]`` that ends a test: a word of its own, outside quotes.

    With none of that kind the last ``]]`` on the line is taken, so that more is read.
    """
    index = start
    escaped = 0
    while index < line_end:
        char = text[index]
        if char == "\\":
            index = escaped = index + 2
            continue
        if char in "'\"":
            closed = text.find(char, index + 1, line_end)
            while char == '"' and closed > 0 and text[closed - 1] == "\\":
                closed = text.find(char, closed + 1, line_end)
            if closed < 0:
                break
            index = closed
        elif text.startswith("]]", index) and index != escaped and text[index - 1].isspace():
            return index + 2
        index += 1
    last = text.rfind("]]", start, line_end)
    return None if last < 0 else last + 2


def _expansion_end(text: str, start: int, *, in_double: bool) -> int | None:
    """Offset past the ``}`` that closes the ``${`` at ``start``: a quoted one does not."""
    opened: list[str] = []
    index = start
    while index < len(text):
        char = text[index]
        if char == "\\":
            index += 2
            continue
        if text.startswith(_EXPANSION, index):
            opened.append(_EXPANSION)
            index += 2
            continue
        if char == '"':
            if opened[-1] == '"':
                opened.pop()
            else:
                opened.append('"')
        elif char == "'" and not in_double and '"' not in opened:
            index = text.find("'", index + 1)
            if index < 0:
                return None
        elif char == "}" and opened[-1] == _EXPANSION:
            opened.pop()
            if not opened:
                return index + 1
        index += 1
    return None
