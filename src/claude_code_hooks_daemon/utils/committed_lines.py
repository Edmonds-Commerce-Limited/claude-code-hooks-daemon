"""Which lines of a text are not in the committed version of its file (GitHub #1076).

A guard that judges written text can ask here what the write really adds: a line that ``HEAD``
holds in the same place is restored or kept, not new.
"""

from difflib import SequenceMatcher
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.utils.git_repo import run_git

#: Lines compared one by one on either side, between the common start and the common end. Past
#: it every line in between counts as new.
MAX_COMPARED_LINES: Final[int] = 1000


def content_at_head(path: Path) -> str | None:
    """The text of ``path`` in ``HEAD``, or ``None`` when git holds none or cannot answer."""
    if not path.parent.is_dir():
        return None
    # `cat-file` prints the blob as it is; `show` would run a text conversion.
    shown = run_git(
        path.parent, "cat-file", "blob", f"HEAD:./{path.name}", timeout=Timeout.GIT_CONTEXT
    )
    return shown.stdout if shown.returncode == 0 else None


def new_lines(before: str, after: str) -> set[int]:
    """The numbers, from 0, of the lines of ``after`` that ``before`` does not hold there.

    One more copy of a line is new. Where two lines changed places, one of them is.
    """
    old, new = before.split("\n"), after.split("\n")
    start = 0
    while start < min(len(old), len(new)) and old[start] == new[start]:
        start += 1
    end = 0
    while end < min(len(old), len(new)) - start and old[-1 - end] == new[-1 - end]:
        end += 1
    old, middle = old[start : len(old) - end], new[start : len(new) - end]
    if max(len(old), len(middle)) > MAX_COMPARED_LINES:
        return set(range(start, start + len(middle)))
    changed: set[int] = set()
    for tag, _, _, first, last in SequenceMatcher(None, old, middle, autojunk=False).get_opcodes():
        if tag != "equal":
            changed.update(range(start + first, start + last))
    return changed
