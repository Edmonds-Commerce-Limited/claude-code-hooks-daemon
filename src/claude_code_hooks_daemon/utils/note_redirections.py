"""Output redirections that write a note, which no shell of the command reads (GitHub #842).

What ``echo`` prints into a file may be run later, so its quoted text is judged like a command.
Text for a plain name with the ending of a text file is not, as long as the command cannot come
back to that file. The answer relaxes a guard: whatever is not read here stays a redirection.
The caller has ruled out a second shell in the text.
"""

from __future__ import annotations

import re
from typing import Final

from claude_code_hooks_daemon.utils.shell_segmentation import mask_quoted

#: Endings of files people read and nothing runs.
_NOTE: Final = r"(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_-][A-Za-z0-9_.-]*\.(?:txt|md|rst|log|csv)"
_TARGET: Final = re.compile(
    rf"(?:(?P<bare>{_NOTE})|'(?P<single>{_NOTE})'|\"(?P<double>{_NOTE})\")(?=[\s;&|)]|$)"
)
_OPERATOR: Final = re.compile(r"(?<![<>&0-9])[12]?>>?(?![>&|(])[ \t]*")
#: A word made of these may name the file without spelling it.
_GLOB: Final = re.compile(r"[*?\[]")
_COMPUTED: Final = re.compile(r"[$`]")


def without_note_redirections(text: str) -> str:
    """``text``, offsets kept, with each redirection into a note blanked.

    It comes back as it is when another word names, or may stand for, one of the notes.
    """
    if ">" not in text:
        return text
    out = list(text)
    names: list[str] = []
    for operator in _OPERATOR.finditer(mask_quoted(text, keep_double=False)):
        target = _TARGET.match(text, operator.end())
        if target is None:
            continue
        names.append(target.group(target.lastgroup or "bare").rsplit("/", 1)[-1])
        out[operator.start() : target.end()] = " " * (target.end() - operator.start())
    if not names:
        return text
    left = "".join(out)
    if (
        any(name in left for name in names)
        or _GLOB.search(mask_quoted(left, keep_double=False)) is not None
        or _COMPUTED.search(mask_quoted(left, keep_double=True)) is not None
    ):
        return text
    return left
