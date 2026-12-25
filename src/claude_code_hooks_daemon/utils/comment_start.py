"""Which ``#`` at a word's start is text to bash, not a comment (GitHub #984, #1171).

A reader that skips comments skips what stands behind one. Inside an expansion
(``${x% #*}``), arithmetic, a test (``[[ $a =~ (#|b) ]]``) or a pattern group (``@(#|b)``) the
sign is text, and what follows on the line runs. Where only a comment could hide the end of such
a construct the sign is called text too: a guard then reads more, never less.
"""

from __future__ import annotations

from typing import Final

from claude_code_hooks_daemon.utils.heredoc_operators import COMMENT_PRECEDERS

_NONE: Final[frozenset[int]] = frozenset()
_EXPANSION: Final = "${"
_TEST: Final = "[["
_ARITHMETIC: Final = "(("
#: The signs before the ``(`` of a pattern group.
_PATTERN_SIGNS: Final = "@?*+!"


def hashes_that_are_text(text: str) -> frozenset[int]:
    """Offsets of each ``#`` that stands inside a construct in which it starts no comment."""
    if "#" not in text or not any(opener in text for opener in (_EXPANSION, _TEST, "(")):
        return _NONE
    found: set[int] = set()
    length = len(text)
    index = escaped = 0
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
                index = end
                continue
        index += 1
    return frozenset(found)


def _line_end(text: str, index: int) -> int:
    end = text.find("\n", index)
    return len(text) if end < 0 else end


def _end(text: str, start: int, kind: str, *, in_double: bool) -> int | None:
    """Offset past the construct that opens at ``start``, or None when it is not closed."""
    if kind == _EXPANSION:
        return _expansion_end(text, start, in_double=in_double)
    line_end = _line_end(text, start)
    if kind == _PATTERN_SIGNS:
        depth = 0
        for index in range(start + 1, line_end):
            depth += {"(": 1, ")": -1}.get(text[index], 0)
            if depth == 0:
                return index + 1
        return None
    closed = text.find("]]" if kind == _TEST else "))", start + 2, line_end)
    return None if closed < 0 else closed + 2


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
