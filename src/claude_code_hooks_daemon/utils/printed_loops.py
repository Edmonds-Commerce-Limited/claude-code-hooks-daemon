"""Quoted texts that a ``while read`` loop only prints again (GitHub #1125).

``printf '%s\\n' '* one' | while read -r l; do echo "$l"; done`` names no file: the star is
quoted, and so is each variable that holds it. The answer relaxes a guard, so it is closed by
construction: one printing command, one loop whose body only prints, and beside them no command
that could hand a text on. Every other text is left to the caller as it is.
"""

from __future__ import annotations

import re
from typing import Final

from claude_code_hooks_daemon.utils.shell_segmentation import mask_quoted

#: Words of a printing command once quoted text is blank: no variable, glob, pipe or redirection.
_PLAIN: Final = r"[^$`*?\[\]{}()<>|;&#~\n\\]"
_PRINTS: Final = rf"(?P<%s>(?:echo|printf)[ \t](?![ \t]*-){_PLAIN}*)"
_PRINTED: Final = rf"(?:echo|printf)[ \t](?![ \t]*-){_PLAIN}*[;\n]\s*"
_LOOP: Final = (
    r"while[ \t]+(?:IFS=(?:\"[ ]*\"|'[ ]*')?[ \t]+)?read(?:[ \t]+-r)?(?:[ \t]+[A-Za-z_]\w*)+[ \t]*"
    rf"[;\n]\s*do\s+(?:{_PRINTED})+done"
)
_READ_LOOP: Final = re.compile(
    rf"(?:(?<=[;\n])|\A)[ \t]*(?:{_PRINTS % 'piped'}\|\s*{_LOOP}"
    rf"|{_LOOP}[ \t]*<[ \t]+<\({_PRINTS % 'given'}\))[ \t]*(?=[;\n]|\Z)"
)
_QUOTED: Final = re.compile(r"\"[^\"]*\"|'[^']*'")
#: What a later command could take a printed text by, or run one with.
_HANDS_ON: Final = re.compile(
    r"[$`{}()<>|&]|(?:^|[\s;/])(?:eval|exec|source|\.|coproc|alias|function|enable|trap|\w*sh)(?=[\s;]|$)"
)
#: Commands that run no text and decode no name: all that may stand beside a loop.
_BESIDE: Final = frozenset(
    {"cd", "date", "echo", "git", "grep", "ls", "mkdir", "printf", "pwd", "set", "sleep", "true"}
)
_STATEMENT_END: Final = re.compile(r"[;\n]")
_SUBSTITUTES: Final = re.compile(r"\$[({\[]|`")


def _only_plain_commands(text: str, masked: str, loops: list[re.Match[str]]) -> bool:
    """Whether nothing beside ``loops`` hands a text on, runs one or spells one with an escape."""
    edges = [0, *(edge for loop in loops for edge in loop.span()), len(text)]
    outside = [slice(*pair) for pair in zip(edges[::2], edges[1::2], strict=True)]
    if any("\\" in text[part] or _HANDS_ON.search(masked[part]) for part in outside):
        return False
    statements = (one for part in outside for one in _STATEMENT_END.split(masked[part]))
    return all(words[0] in _BESIDE for words in map(str.split, statements) if words)


def without_printed_again(text: str) -> str:
    """``text`` with each quoted word a loop only prints again left empty."""
    pieces: list[str] = []
    copied_to = 0
    for start, end in printed_again_spans(text):
        pieces += [text[copied_to:start], "''"]
        copied_to = end
    return "".join([*pieces, text[copied_to:]])


def printed_again_spans(text: str) -> list[tuple[int, int]]:
    """``(start, end)`` of each quoted word a loop of ``text`` reads and only prints."""
    if "while" not in text or "\\\n" in text:
        return []
    masked = mask_quoted(text, keep_double=False)
    loops = [*_READ_LOOP.finditer(masked)]
    if not loops or not _only_plain_commands(text, masked, loops):
        return []
    shown = mask_quoted(text, keep_double=True)
    if any(_SUBSTITUTES.search(shown, loop.start(), loop.end()) for loop in loops):
        return []
    found: list[tuple[int, int]] = []
    for loop in loops:
        start, end = loop.span("piped" if loop["piped"] is not None else "given")
        found += [word.span() for word in _QUOTED.finditer(masked, start, end)]
    return found
