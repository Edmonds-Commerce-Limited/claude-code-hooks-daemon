"""What to add to advice that names a config key to set (Plan 00645).

The daemon that gives the advice may be newer than the release the project pins
in ``daemon.expected_version``. A key that release does not know then stops, or
does nothing in, the daemon of every other checkout.
"""

from __future__ import annotations

import json
import logging
from functools import lru_cache
from typing import Any, Final

from claude_code_hooks_daemon.config.surface import SURFACES_DIR, surface_file_name
from claude_code_hooks_daemon.config.surface_keys import KeyStatus, key_status
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue

logger = logging.getLogger(__name__)

#: OPAQUE is not judged, so nothing is said about it.
_NOT_KNOWN: Final[frozenset[KeyStatus]] = frozenset(
    {KeyStatus.IGNORED, KeyStatus.DEGRADED, KeyStatus.UNKNOWN}
)


def upgrade_first(pin: str | None, key: str, *, since: str) -> str | None:
    """The sentence for a ``key`` the release ``pin`` does not know, else None.

    ``since`` is a release that knows it. None too without a pin, for a pin whose
    release cannot be judged here, and for a pin that is not older than ``since``:
    a later release that does not know the key has lost it, and no upgrade helps.
    """
    from claude_code_hooks_daemon.install.version_parse import parse_version_tuple

    surface = None if pin is None else _surface(pin)
    if pin is None or surface is None or key_status(surface, key) not in _NOT_KNOWN:
        return None
    if parse_version_tuple(pin) >= parse_version_tuple(since):
        return None
    return (
        f"Upgrade the project's daemon to v{since} or later first: the project pins v{pin} "
        "(`daemon.expected_version`), which does not know this key."
    )


@lru_cache(maxsize=1)
def _surface(pin: str) -> dict[str, Any] | None:
    """The config surface of release ``pin``, or None when none ships for it."""
    surface: dict[str, Any] | None = None
    try:
        path = SURFACES_DIR / surface_file_name(pin)
        if path.is_file():
            surface = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        log_and_continue(
            logger,
            exc,
            reason=(
                "a pin that names no release this daemon ships a surface for cannot be "
                "judged; the advice is given as without a pin"
            ),
            level=logging.DEBUG,
        )
    return surface
