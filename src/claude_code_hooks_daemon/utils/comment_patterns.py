"""Wildcards and quotes in the comments of a shell text, which mean nothing to the shell.

``#   * second case`` opens no file, so a guard that reads a ``*`` as every file of the folder
must not see it (GitHub #1163). The apostrophe of ``# the user's own`` opens no string, so a guard
that pairs quotes must not see it either (GitHub #842). A name written out in a comment stays.
Where a comment begins is asked of the scanner that finds heredocs, which reports none
where it is not sure how bash reads the text.
"""

from __future__ import annotations

import re
from typing import Final

from claude_code_hooks_daemon.utils.heredoc_operators import scan_heredocs

_WILDCARD: Final = re.compile(r"[*?\[]")
_WORD: Final = re.compile(r"\S+")
#: What opens or joins something in shell text: quotes, substitutions, heredocs, a line joined on.
_OPENER: Final = re.compile(r"['\"`$()<>\\]")
_NEEDS_READING: Final = re.compile(r"#[^\n]*[*?\['\"`$()<>\\]")
#: Stands for each character taken out, so offsets and line numbers are kept.
_BLANK: Final = "_"
#: Stands for an opener: a name beside it stays a word of its own.
_GAP: Final = " "


def _plain_word(word: re.Match[str]) -> str:
    text = word.group()
    return _OPENER.sub(_GAP, text) if _WILDCARD.search(text) is None else _BLANK * len(text)


def with_plain_comments(script: str) -> str:
    """``script`` with no wildcard, quote or other opener in its comments; offsets are kept."""
    if _NEEDS_READING.search(script) is None:
        return script
    pieces: list[str] = []
    copied_to = 0
    for start, end in scan_heredocs(script).comments:
        pieces += [script[copied_to:start], _WORD.sub(_plain_word, script[start:end])]
        copied_to = end
    return "".join([*pieces, script[copied_to:]])
