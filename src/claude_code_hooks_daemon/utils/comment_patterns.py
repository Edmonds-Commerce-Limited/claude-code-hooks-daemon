"""Wildcards in the comments of a shell text, which the shell expands nowhere (GitHub #1163).

``#   * second case`` opens no file, so a guard that reads a ``*`` as every file of the folder
must not see it. Only a word that holds a wildcard is taken out: a name written out in a comment
stays. Where a comment begins is asked of the scanner that finds heredocs, which reports none
where it is not sure how bash reads the text.
"""

from __future__ import annotations

import re
from typing import Final

from claude_code_hooks_daemon.utils.heredoc_operators import scan_heredocs

_COMMENT: Final = "#"
_WILDCARD: Final = re.compile(r"[*?\[]")
_WORD: Final = re.compile(r"\S+")
#: Stands for each character taken out, so offsets and line numbers are kept.
_BLANK: Final = "_"


def _without_wildcard(word: re.Match[str]) -> str:
    text = word.group()
    return text if _WILDCARD.search(text) is None else _BLANK * len(text)


def with_comment_patterns_blanked(script: str) -> str:
    """``script`` with each word of a comment that holds a wildcard replaced by ``_``."""
    if _COMMENT not in script or _WILDCARD.search(script) is None:
        return script
    pieces: list[str] = []
    copied_to = 0
    for start, end in scan_heredocs(script).comments:
        pieces += [script[copied_to:start], _WORD.sub(_without_wildcard, script[start:end])]
        copied_to = end
    return "".join([*pieces, script[copied_to:]])
