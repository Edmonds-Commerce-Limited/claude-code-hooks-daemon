"""Exclusion pathspecs of git (``:!x``, ``:^x``, ``:(exclude)x``), read as git reads them.

Two questions a guard asks: is a word an exclusion at all (then it names nothing the
command reads), and which paths does it surely leave out. The second answer is given only
for the plain forms and ``glob`` magic over one name at any depth; anything else counts as
leaving out nothing, so a search is judged as if the word were not there.
"""

from __future__ import annotations

import fnmatch
import posixpath
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

_SHORT_EXCLUDE: Final[tuple[str, ...]] = (":!", ":^")
_SHORT_MAGIC_END: Final[str] = ":"
_SHORT_MAGIC_CHARS: Final[str] = "/!^"
_LONG_MAGIC: Final[re.Pattern[str]] = re.compile(r"^:\((?P<magic>[^)]*)\)(?P<body>.*)$", re.DOTALL)
_MAGIC_SEPARATOR: Final[str] = ","
_EXCLUDE: Final[str] = "exclude"
_GLOB: Final[str] = "glob"
_ANY_DEPTH: Final[str] = "**/"
_WILDCARDS: Final[frozenset[str]] = frozenset("*?[")
_ESCAPE: Final[str] = "\\"
#: Global options and variables under which a pathspec no longer means what is read here.
_REDEFINING: Final[tuple[str, ...]] = (
    "--literal-pathspecs",
    "--glob-pathspecs",
    "GIT_LITERAL_PATHSPECS=",
    "GIT_GLOB_PATHSPECS=",
)


@dataclass(frozen=True)
class GitExclusion:
    """An understood exclusion: its pattern, and whether ``glob`` magic reads it."""

    body: str
    glob: bool

    def leaves_out(self, relative: str, *, is_dir: bool) -> bool:
        """Does git surely leave out ``relative`` (from where git runs), and all below a folder?

        Without ``glob`` magic a ``*`` crosses ``/``, and a pattern with no wildcard names
        a file or a whole folder. A wildcard is matched against files only: ``*x`` matches
        a folder ``ax`` and nothing in it.
        """
        if self.glob:
            name = self.body.removeprefix(_ANY_DEPTH)
            return not is_dir and fnmatch.fnmatchcase(posixpath.basename(relative), name)
        if _WILDCARDS.intersection(self.body):
            return not is_dir and fnmatch.fnmatchcase(relative, self.body)
        folder = self.body.rstrip("/")
        return relative == folder or relative.startswith(f"{folder}/")


def _parts(word: str) -> tuple[set[str], str] | None:
    """The magic words of an exclusion and its pattern, or None when ``word`` is none."""
    if word.startswith(_SHORT_EXCLUDE):
        return {_EXCLUDE}, word[len(_SHORT_EXCLUDE[0]) :]
    match = _LONG_MAGIC.match(word)
    if match is None:
        return None
    magic = {part.strip() for part in match["magic"].split(_MAGIC_SEPARATOR)}
    return (magic, match["body"]) if _EXCLUDE in magic else None


def is_exclusion(word: str) -> bool:
    """Is the pathspec ``word`` an exclusion, whatever other magic it carries?"""
    return _parts(word) is not None


def exclusion_of(word: str) -> GitExclusion | None:
    """The exclusion ``word`` names, or None when it is none or not surely understood."""
    parts = _parts(word)
    if parts is None:
        return None
    magic, body = parts
    if word.startswith(_SHORT_EXCLUDE):
        if body.startswith(_SHORT_MAGIC_END):
            body = body.removeprefix(_SHORT_MAGIC_END)
        elif body[:1] in _SHORT_MAGIC_CHARS:
            # `:!/x` is read from the top of the repository, not from here.
            return None
    if not body or _ESCAPE in body or not magic <= {_EXCLUDE, _GLOB}:
        return None
    glob = _GLOB in magic
    if glob and (not body.startswith(_ANY_DEPTH) or "/" in body.removeprefix(_ANY_DEPTH)):
        return None
    return GitExclusion(body, glob)


def pathspecs_are_redefined(words: Sequence[str]) -> bool:
    """Does an option or a variable among ``words`` give pathspecs another meaning?"""
    return any(word.startswith(_REDEFINING) for word in words)
