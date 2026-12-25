"""Which folder a command is in for certain once its first ``cd`` has run (GitHub #1170).

``cd sub && wc -l *`` opens what lies in ``sub``, and nothing of the folder it started in. A
guard that judges a word from every folder a command passes through may leave the first out
here. The answer relaxes a guard, so a shape that is not known for certain has none.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.utils.path_predicates import path_is_dir

#: A ``cd`` to one literal folder and the sign that ends it. After ``;`` or a line break the
#: rest also runs when ``cd`` failed, so the folder must exist whichever sign it is.
_MOVE: Final = re.compile(
    r"\s*cd[ \t]+(?:'(?P<single>[\w./@%+,: -]+)'|\"(?P<double>[\w./@%+,: -]+)\""
    r"|(?P<bare>[\w./@%+,:-]+))[ \t]*(?:&&|;(?!;)|\n)"
)
#: A group that is the whole command, and holds no other.
_WHOLE_GROUP: Final = re.compile(r"\s*\((?P<body>[^()]*)\)\s*")
_QUOTES: Final = str.maketrans("", "", "'\"\\")
#: Text with which a later command may be back in the first folder, or in one not known here.
_MAY_RETURN: Final = re.compile(
    r"OLDPWD|CDPATH|popd|~[-+0-9]"
    r"|\b(?:cd|pushd)\b(?![ \t]+[\w./@%+,:])"
    r"|(?:-C|--chdir)[=\s]*[$`]"
)


def after_leading_moves(command: str, cwd: str | None) -> tuple[str, str] | None:
    """The folder ``command`` is in once its first moves have run, and the text that follows.

    ``None`` when it starts with no ``cd`` that is certain to succeed, or may move back.
    """
    group = _WHOLE_GROUP.fullmatch(command)
    rest = command if group is None else group.group("body")
    folder: str | None = None
    while (move := _MOVE.match(rest)) is not None:
        target = move.group(move.lastgroup or "bare")
        if target.startswith("-") or (cwd is None and not target.startswith("/")):
            break
        reached = os.path.normpath(Path(folder or cwd or "/") / target)
        if not path_is_dir(reached, unreadable_means=False) or not os.access(reached, os.X_OK):
            break
        folder, rest = reached, rest[move.end() :]
    if folder is None or _MAY_RETURN.search(rest.translate(_QUOTES)) is not None:
        return None
    return folder, rest
