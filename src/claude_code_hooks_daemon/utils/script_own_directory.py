"""Place a written script's own directory, so its first ``cd`` is judged like a literal one.

A script that opens with ``cd "$(dirname "${BASH_SOURCE[0]}")"`` (or, in an
executed script, the ``$0`` spelling) moves to the directory of the file being
written, and the Write names that file. Two rewrites make the secret guard read
such a script as it runs:

* ``$(dirname "${BASH_SOURCE[0]}")`` becomes the literal directory of the file,
  so a ``cd`` to it is an ordinary placed move and later relative words resolve
  from there. The ``$0`` spellings are placed only in a file that starts with a
  shebang line: a file without one may be sourced, where ``$0`` names the caller.
* ``$(cd DIR && pwd)`` is a query run in a subshell: it never moves the script,
  and it prints DIR as an absolute path. When DIR is itself an absolute, plainly
  spelled path (the placed own directory is one), or a lone variable the guard
  cannot place either way, it is replaced by DIR, so the
  directory's name is still judged and paths built on it still resolve from
  anywhere. Any other query, and any substitution that does more inside the
  moved directory, keeps its words and is judged as it always was.

A Makefile is left as written: ``$(...)`` there is make's own syntax. So is a
file holding a heredoc, a shell ``-c`` program, ``su -c``, ``ssh`` or ``eval``,
where a nested body's ``$0`` and ``BASH_SOURCE`` are not this file's. The guard
places only a whole written file, never an Edit's fragment.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Final

#: File names and suffixes of Makefiles, where ``$(...)`` is not a shell substitution.
_MAKEFILE_NAMES: Final[frozenset[str]] = frozenset({"Makefile", "makefile", "GNUmakefile"})
_MAKEFILE_SUFFIX: Final[str] = ".mk"

#: ``${BASH_SOURCE}`` or ``${BASH_SOURCE[0]}``, bare or double-quoted: always this file.
_SOURCE_WORD: Final[str] = r'(?:"\$\{BASH_SOURCE(?:\[0\])?\}"|\$\{BASH_SOURCE(?:\[0\])?\})'
#: ``$0`` or ``${0}``, bare or double-quoted: this file only when it is executed.
#: Both spellings take their quotes in pairs: removing a lone quote would re-pair
#: every later quote in the file.
_ZERO_WORD: Final[str] = r'(?:"\$(?:0|\{0\})"|\$(?:0|\{0\}))'


def _lookup(word: str) -> re.Pattern[str]:
    return re.compile(rf"\$\(\s*dirname\s+(?:--\s+)?{word}\s*\)")


_SOURCE_DIRECTORY: Final[re.Pattern[str]] = _lookup(_SOURCE_WORD)
_ZERO_DIRECTORY: Final[re.Pattern[str]] = _lookup(_ZERO_WORD)

#: A directory text the rewrite may place into shell text without quoting it.
_PLAIN_DIRECTORY: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9_./+@:%,=~-]+")

#: One word with no command substitution, operator or redirect in it.
_QUIET_WORD: Final[str] = r"""(?:"[^"`$()]*(?:\$\{?\w+\}?[^"`$()]*)*"|'[^']*'|[^\s"'`$;&|<>()]+)"""
_PURE_DIRECTORY_QUERY: Final[re.Pattern[str]] = re.compile(
    rf"\$\(\s*cd\s+(?:--\s+)?(?P<directory>{_QUIET_WORD})\s*&&\s*pwd(?:\s+-[LP])?\s*\)"
)


def directory_of_written_file(path: str) -> str | None:
    """The directory of the absolute ``path``, when it can be written into shell text as is."""
    written = Path(os.path.normpath(path))
    if not written.is_absolute():
        return None
    directory = str(written.parent)
    return directory if _PLAIN_DIRECTORY.fullmatch(directory) else None


def is_makefile_path(path: str) -> bool:
    """Whether ``path`` names a Makefile: the one definition the secret-file guard shares."""
    name = Path(path).name
    return name in _MAKEFILE_NAMES or name.endswith(_MAKEFILE_SUFFIX)


#: A lone variable reference: the guard cannot place it as a query or as itself.
_PLAIN_VARIABLE: Final[re.Pattern[str]] = re.compile(r"\$(?:[A-Za-z_]\w*|\{[A-Za-z_]\w*\})")

#: A heredoc or a ``-c`` program: a nested body where ``$0`` and ``BASH_SOURCE`` name something else.
_NESTED_SHELL_BODY: Final[re.Pattern[str]] = re.compile(
    # A heredoc (not a here-string `<<<`), whose delimiter starts with a name.
    r"(?<!<)<<-?\s*['\"\\]?[A-Za-z_]"
    # A shell, or "$SHELL", given a -c program, in any option cluster or position.
    r"""|(?:\b(?:ba|da|k|z)?sh\b|\$\{?SHELL\}?"?)\s+(?:-[A-Za-z-]+\s+)*-[A-Za-z]*c[A-Za-z]*\b"""
    # Other runners of a separate body.
    r"|\bsu\b[^\n]*\s-c\b|\bssh\b|\beval\b"
)


def _queried_directory(found: re.Match[str]) -> str:
    """The directory a pure ``cd && pwd`` query names, when it is absolute and plainly spelled.

    Only then is the replacement the same single word the query printed, wherever
    it sits; any other query is returned unchanged and judged as it always was.
    """
    word = found.group("directory")
    if len(word) >= 2 and word[0] == word[-1] == '"':
        word = word[1:-1]
    if word.startswith("/") and _PLAIN_DIRECTORY.fullmatch(word):
        return word
    if _PLAIN_VARIABLE.fullmatch(word):
        return word
    return found.group(0)


def place_own_directory(content: str, path: str) -> str:
    """``content`` with its own-directory lookups placed and its pure ``cd && pwd`` queries resolved.

    The lookups are left as written when ``path`` is not an absolute path of a
    plainly spelled directory; nothing is changed in a Makefile or in a file that
    holds a nested shell body.
    """
    if is_makefile_path(path) or _NESTED_SHELL_BODY.search(content):
        return content
    directory = directory_of_written_file(path)
    if directory is not None:
        content = _SOURCE_DIRECTORY.sub(lambda _found: directory, content)
        if content.startswith("#!"):
            content = _ZERO_DIRECTORY.sub(lambda _found: directory, content)
    return _PURE_DIRECTORY_QUERY.sub(_queried_directory, content)
