"""Which path each judged call arrived through (Plan 00652 Task 2.3).

The relay-direct hook command (a settings command that calls the relay without
the bash forwarder in front) saves the forwarder's hop. A relay that cannot run
falls back to that forwarder, silently and permanently, and the saving is then
lost without anyone noticing. The daemon therefore counts every judged call by
the path it arrived through, and ``status`` reports the share that came through
the forwarder.

What the daemon can see:

- the legacy socket (an enveloped request) is the bash forwarder's own path, so
  every call on it is counted as forwarder, including one whose peer credentials
  (``SO_PEERCRED``) could not be read: the socket names the path, the peer does
  not;
- an event-socket peer carrying ``HOOKS_DAEMON_RELAY_DAEMON_ROOT`` was started by
  the forwarder's relay guard, which is what sets it; a relay started by a
  settings command derives the daemon root itself and does not;
- a peer whose environment cannot be read (including a failed ``SO_PEERCRED``) is
  counted on its own as unknown, never guessed.

Known limit: the marker is tested for presence, not compared with this daemon's
root. A ``HOOKS_DAEMON_RELAY_DAEMON_ROOT`` leaked into Claude Code's own
environment is inherited by every relay it starts, so every direct call then
counts as forwarder. The value is not checked because the forwarder bakes its own
spelling of the root (symlinks, relative segments) and a mismatch there would
count real forwarder calls as direct, which is the worse error.
"""

from __future__ import annotations

from enum import Enum
from typing import Any

from claude_code_hooks_daemon.constants.protocol import RELAY_DAEMON_ROOT_ENV

#: ``(environ, why-unreadable)``, as ``cron_hosts.process_environ`` returns it.
PeerEnviron = tuple[dict[str, str] | None, str | None]


class ArrivalPath(Enum):
    """How one judged call reached the daemon."""

    FORWARDER = "via_forwarder"
    DIRECT = "direct"
    UNKNOWN = "unknown"


def classify_event_socket_peer(peer_environ: PeerEnviron | None) -> ArrivalPath:
    """The path an event-socket call came through, from its peer's environment."""
    if peer_environ is None or peer_environ[0] is None:
        return ArrivalPath.UNKNOWN
    if peer_environ[0].get(RELAY_DAEMON_ROOT_ENV):
        return ArrivalPath.FORWARDER
    return ArrivalPath.DIRECT


class ArrivalCounter:
    """Counts of judged calls per arrival path.

    Updated only on the daemon's event loop thread, so it needs no lock.
    """

    def __init__(self) -> None:
        self._counts: dict[ArrivalPath, int] = dict.fromkeys(ArrivalPath, 0)

    def record(self, path: ArrivalPath) -> None:
        """Count one judged call."""
        self._counts[path] += 1

    def to_dict(self) -> dict[str, Any]:
        """The counts, and the share that came through the forwarder (None before any call)."""
        total = sum(self._counts.values())
        share = self._counts[ArrivalPath.FORWARDER] / total if total else None
        return {
            **{path.value: count for path, count in self._counts.items()},
            "forwarder_share": share,
        }


def forwarder_share_line(arrivals: dict[str, Any]) -> str | None:
    """The one status line, or None when there is nothing to say yet.

    Tolerates a health answer from a daemon older than this field.
    """
    share = arrivals.get("forwarder_share")
    if share is None:
        return None
    total = sum(int(arrivals.get(path.value, 0)) for path in ArrivalPath)
    forwarded = int(arrivals.get(ArrivalPath.FORWARDER.value, 0))
    return f"Calls through the bash forwarder: {forwarded} of {total} ({share * 100:.0f}%)"
