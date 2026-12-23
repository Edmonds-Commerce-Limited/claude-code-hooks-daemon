"""The permanent-deletion event log (Plan 00665).

Every permanent deletion of scratch appends one JSON line to a single file in the
daemon's untracked directory, so a removal can be traced after the content is gone.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Final

#: Where every permanent deletion appends its event line.
EVENTS_FILE_NAME: Final[str] = "scratch-disposal-events.jsonl"


def append_event(path: Path, event: dict[str, object]) -> None:
    """Append one JSON line to ``path``, creating its directory; synced before returning."""
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(event, sort_keys=True) + "\n"
    with path.open("a", encoding="utf-8") as handle:
        handle.write(line)
        handle.flush()
        os.fsync(handle.fileno())
