"""Place a written script's own directory, so its first ``cd`` is judged like a literal one.

A script that opens with ``cd "$(dirname "${BASH_SOURCE[0]}")"`` (or the ``$0``
spelling) moves to the directory of the file being written, and the Write names
that file. Two rewrites make the secret guard read such a script as it runs:

* ``$(dirname "${BASH_SOURCE[0]}")`` and its ``$0`` spellings become the literal
  directory of the file, so a ``cd`` to it is an ordinary placed move and later
  relative words resolve from there.
* ``$(cd DIR && pwd)`` is a query run in a subshell: it never moves the script,
  so it is replaced by a plain variable reference. Only that exact shape is
  replaced; a substitution that does anything else inside the moved directory
  keeps its words and is judged as it always was.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Final

#: What stands in for a ``$(cd DIR && pwd)`` once it is known to move nothing.
_PROBED_DIRECTORY_REFERENCE: Final[str] = "${probed_directory}"

#: ``$0``, ``${0}``, ``${BASH_SOURCE}`` or ``${BASH_SOURCE[0]}``, bare or double-quoted.
_OWN_FILE_WORD: Final[str] = r'"?\$(?:0|\{0\}|\{BASH_SOURCE(?:\[0\])?\})"?'
_OWN_DIRECTORY: Final[re.Pattern[str]] = re.compile(
    rf"\$\(\s*dirname\s+(?:--\s+)?{_OWN_FILE_WORD}\s*\)"
)

#: A directory text the rewrite may place into shell text without quoting it.
_PLAIN_DIRECTORY: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9_./+@:%,=~-]+")

#: One word with no command substitution, operator or redirect in it.
_QUIET_WORD: Final[str] = (
    r"""(?:"[^"`$()]*(?:\$\{?\w+\}?[^"`$()]*)*"|'[^']*'|[^\s"'`$;&|<>()]+)"""
)
_PURE_DIRECTORY_QUERY: Final[re.Pattern[str]] = re.compile(
    rf"\$\(\s*cd\s+(?:--\s+)?{_QUIET_WORD}\s*&&\s*pwd(?:\s+-[LP])?\s*\)"
)


def directory_of_written_file(path: str) -> str | None:
    """The directory of the absolute ``path``, when it can be written into shell text as is."""
    written = Path(os.path.normpath(path))
    if not written.is_absolute():
        return None
    directory = str(written.parent)
    return directory if _PLAIN_DIRECTORY.fullmatch(directory) else None


def place_own_directory(content: str, path: str) -> str:
    """``content`` with its own-directory lookups placed and its pure ``cd && pwd`` queries set aside.

    The lookups are left as written when ``path`` is not an absolute path of a
    plainly spelled directory.
    """
    directory = directory_of_written_file(path)
    if directory is not None:
        content = _OWN_DIRECTORY.sub(lambda _found: directory, content)
    return _PURE_DIRECTORY_QUERY.sub(lambda _found: _PROBED_DIRECTORY_REFERENCE, content)
