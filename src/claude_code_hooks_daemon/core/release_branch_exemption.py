"""An authorised release is never refused by the branch pool (Plan 00665 C3).

The release branch ``release/<version>`` is cut by a human-authorised release, so a full
pool must not stop it. The exemption is narrow and read from on-disk state, never from
the command's text alone: the name must be exactly ``release/N.N.N`` AND either
``untracked/release-state.json`` records that version, or a release authorisation that
``release-authorise`` accepted has an open window (pending, or already used).
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Final

from claude_code_hooks_daemon.core.release_authorise import (
    AUTHORISATION_FILE,
    USED_AUTHORISATION_FILE,
    _window_open,
)

logger = logging.getLogger(__name__)

RELEASE_STATE_FILE: Final = "untracked/release-state.json"
_RELEASE_NAME: Final = re.compile(r"release/(\d+\.\d+\.\d+)")


def _read_object(path: Path) -> dict[str, Any] | None:
    """The JSON object at ``path``, or None when it is absent, unreadable or not an object."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        logger.warning("release exemption: %s is unreadable (%s); no exemption", path, exc)
        return None
    return document if isinstance(document, dict) else None


def authorised_release_reason(root: Path, name: str | None, now_ms: int) -> str | None:
    """Why creating branch ``name`` is an authorised release, or None when it is not.

    Args:
        root: The checkout root whose ``untracked/`` holds the release state.
        name: The branch being created.
        now_ms: The clock in milliseconds, for the authorisation window.
    """
    match = _RELEASE_NAME.fullmatch(name or "")
    if match is None:
        return None
    version = match.group(1)
    state = _read_object(root / RELEASE_STATE_FILE)
    if state is not None and state.get("version") == version:
        return f"{RELEASE_STATE_FILE} records the authorised release of {version}"
    for relative in (AUTHORISATION_FILE, USED_AUTHORISATION_FILE):
        window = _read_object(root / relative)
        if window is not None and _window_open(window, now_ms):
            return f"{relative} holds an open release authorisation"
    return None
