"""A plain listing of a folder in place of an operand, read as the file pattern it stands for.

``cat $(ls)`` opens what ``cat *`` opens. Only a listing that names every file of the folder the
command runs in is read so: one that is narrowed, cut or of another folder prints other words.
"""

import re
from typing import Final

_LISTING: Final[re.Pattern[str]] = re.compile(
    r"\\.|'[^']*'|\"(?:[^\"\\]|\\.)*\""
    r"|(?<![^\s=])(?:\$\(|`)[ \t]*ls(?P<letters>(?:[ \t]+-[1rtUSaA]+)*)(?:[ \t]+\./?)?[ \t]*"
    r"(?:\|[ \t]*sort(?:[ \t]+-[a-zA-Z]+)*[ \t]*)?(?P<closer>\)|`)(?=[\s;|&)]|$)",
    re.DOTALL,
)
_EVERY_NAME: Final[str] = "*"
_HIDDEN_NAMES: Final[str] = ".*"
_SHOWS_HIDDEN: Final[re.Pattern[str]] = re.compile(r"[aA]")
#: Commands that print or test the names they are given and open none of the files.
_OPEN_NOTHING: Final[frozenset[str]] = frozenset({"echo", "printf", "[", "[[", "test", ":"})
_STATEMENT_END: Final[re.Pattern[str]] = re.compile(r"[;&|\n]+")
#: Words that stand in front of a statement's command.
_LEADING_WORDS: Final[frozenset[str]] = frozenset(
    {"do", "then", "else", "elif", "if", "while", "until", "!", "{", "("}
)
_LOOP: Final[str] = "for"


def with_listings_as_patterns(command: str) -> str:
    """``command`` with each unquoted ``$(ls)`` or backtick listing written as ``*``."""
    if "ls" not in command:
        return command
    return _LISTING.sub(_as_pattern, command)


def _as_pattern(found: re.Match[str]) -> str:
    """The pattern for a listing; any other text the search steps over stays as it is."""
    if found["closer"] is None:
        return found[0]
    before, after = found.string[: found.start()], found.string[found.end() :]
    assigned = before.endswith("=")
    head = _command_of(_STATEMENT_END.split(before)[-1])
    if assigned or head == _LOOP:
        # The names are in a variable, so what uses one later decides.
        uses = [text for text in _STATEMENT_END.split(after) if "$" in text]
        if all(_command_of(text) in _OPEN_NOTHING for text in uses):
            return found[0]
    elif head in _OPEN_NOTHING:
        return found[0]
    if _SHOWS_HIDDEN.search(found["letters"]) and not assigned:
        # An assignment ends at a blank, so there the hidden names stay unread.
        return f"{_EVERY_NAME} {_HIDDEN_NAMES}"
    return _EVERY_NAME


def _command_of(statement: str) -> str:
    """The first word of ``statement`` that is no keyword, or an empty text."""
    return next((word for word in statement.split() if word not in _LEADING_WORDS), "")
