"""Swap a deployed script for a complete new file (GitHub #1049).

Claude Code can start a hook at any moment, and bash reads a script while it runs it. A
script that is truncated and written again is a syntax error for a call in that window, so
the new text goes into a file beside it, which is then moved over the old one. The shell
half of the deployment does the same (``scripts/install/replace_file.sh``).
"""

from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.utils.temp_names import unique_temp_path

_EXEC_BITS: Final[int] = 0o111
_NEW_SCRIPT_MODE: Final[int] = 0o755


def replace_script(path: Path, text: str, *, make_executable: bool = True) -> None:
    """Put ``text`` at ``path`` in one step, making its folder when it is missing.

    An existing file keeps its mode, and its owner when root replaces it; a link is
    followed, so what it leads to is replaced.

    Args:
        path: The script to replace or create.
        text: Its new content.
        make_executable: Add the execute bits.

    Raises:
        OSError: The new file could not be written or moved. The old one is unchanged.
    """
    target = path.resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    staged = unique_temp_path(target)
    try:
        staged.write_text(text)
        mode = _NEW_SCRIPT_MODE
        if target.exists():
            old = target.stat()
            mode = stat.S_IMODE(old.st_mode)
            if os.geteuid() == 0:
                os.chown(staged, old.st_uid, old.st_gid)
        staged.chmod(mode | _EXEC_BITS if make_executable else mode)
        staged.replace(target)
    except OSError:
        staged.unlink(missing_ok=True)
        raise
