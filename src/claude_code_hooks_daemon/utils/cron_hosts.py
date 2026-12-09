"""The hostname a ``persistent_crons`` job's ``hosts:`` is matched against.

Plan 00470 Task 6.1 (owner ruling; issues #60 and #62). A job is global, or
carries ``hosts:`` and is declared only where the EFFECTIVE hostname matches one
of its entries. One resolver and one matcher live here so every consumer of the
declared jobs (the SessionStart assertor, the Stop enforcers, ``cron-pause``,
the tick suppression) agrees on both.

Effective hostname, first non-empty of:

1. ``HOOKS_DAEMON_HOSTNAME`` -- a session takes a role (``cchd-sdlc-runner``)
   without a real hostname entering the tracked, public config;
2. ``CCY_HOST_HOSTNAME`` -- ccy sets it to the host machine's name, since a
   container's own hostname is a random id;
3. ``socket.gethostname()``.

**Whose environment?** The session's. The daemon is a long-lived process whose
environment is whatever started it, so it does not see what the user exported
in the session. The session's value therefore reaches it on the payload, under
:attr:`HookInputField.SESSION_HOSTNAME`: stamped by the ``init.sh`` transport,
or -- on the byte-pump relay, which never rewrites the payload -- by the daemon
reading the environment of the process on the other end of the socket
(:func:`hostname_override_of_process`). :func:`effective_hostname` prefers that
stamp and falls back to this process's own environment, which is the right
answer for the CLI (it runs inside the session) and when no override was set.
"""

from __future__ import annotations

import fnmatch
import logging
import os
import socket
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from claude_code_hooks_daemon.constants.protocol import HookInputField
from claude_code_hooks_daemon.utils.host_identity import ENV_CCY_HOST_HOSTNAME

logger = logging.getLogger(__name__)

#: The session-role override; outranks :data:`ENV_CCY_HOST_HOSTNAME`.
ENV_HOSTNAME_OVERRIDE: Final = "HOOKS_DAEMON_HOSTNAME"

#: Override variables in precedence order.
HOSTNAME_OVERRIDE_ENV_VARS: Final[tuple[str, ...]] = (
    ENV_HOSTNAME_OVERRIDE,
    ENV_CCY_HOST_HOSTNAME,
)


def hostname_override(environ: Mapping[str, str]) -> str | None:
    """The first non-empty override in ``environ``, or None when none is set."""
    for name in HOSTNAME_OVERRIDE_ENV_VARS:
        value = environ.get(name, "").strip()
        if value:
            return value
    return None


def resolve_hostname_from_environ(environ: Mapping[str, str]) -> str:
    """The effective hostname for an environment: its override, else the system's."""
    return hostname_override(environ) or socket.gethostname()


def effective_hostname(hook_input: Mapping[str, Any] | None = None) -> str:
    """The hostname to match ``hosts:`` against.

    Args:
        hook_input: The hook payload, when there is one. Its stamped session
            hostname wins over this process's environment.

    Returns:
        The session's hostname override when the payload carries one, else the
        effective hostname of this process's own environment.
    """
    if hook_input is not None:
        stamped = hook_input.get(HookInputField.SESSION_HOSTNAME)
        if isinstance(stamped, str) and stamped.strip():
            return stamped.strip()
    return resolve_hostname_from_environ(os.environ)


def hostname_matches(hosts: Sequence[str], hostname: str) -> bool:
    """Whether ``hostname`` matches any entry of ``hosts`` (exact, or an fnmatch glob).

    Case-sensitive (``fnmatchcase``): hostnames are compared as written, on
    every platform.
    """
    return any(fnmatch.fnmatchcase(hostname, pattern) for pattern in hosts)


@dataclass(frozen=True, slots=True)
class PeerHostname:
    """What another process's environment says about its hostname override.

    An unreadable environment is kept apart from one that set no override, so
    the caller can say why nothing was found.

    Attributes:
        override: The override the process exported, or None.
        unreadable_because: Why the environment could not be read, or None
            when it was read.
    """

    override: str | None = None
    unreadable_because: str | None = None


def hostname_override_of_process(pid: int) -> PeerHostname:
    """The hostname override exported in another process's environment.

    Reads ``/proc/<pid>/environ``, which a process of the same user may read.
    That is the environment the process was EXECUTED with -- for a hook, the
    session's. Linux only: elsewhere, and for a process that is gone, in
    another PID namespace or not readable by this user, the result says the
    environment was unreadable and why.

    Args:
        pid: The process id. A non-positive id (an unknown peer) is unreadable.
    """
    return peer_hostname_from_environ(*process_environ(pid))


def peer_hostname_from_environ(environ: dict[str, str] | None, reason: str | None) -> PeerHostname:
    """The :class:`PeerHostname` a :func:`process_environ` result describes.

    Lets a caller that already read a process's environment for another purpose
    judge its hostname override without reading ``/proc/<pid>/environ`` again.

    Args:
        environ: The environment, or None when it could not be read.
        reason: Why it could not be read (used only when ``environ`` is None).
    """
    if environ is None:
        return PeerHostname(unreadable_because=reason)
    return PeerHostname(override=hostname_override(environ))


def process_environ(pid: int) -> tuple[dict[str, str] | None, str | None]:
    """Another process's environment as ``(environ, None)``, or ``(None, why)``.

    Reads ``/proc/<pid>/environ``; see :func:`hostname_override_of_process` for
    what that is the environment OF and when it cannot be read. The reason never
    carries a value from the environment.
    """
    if pid <= 0:
        return None, f"no usable peer pid ({pid})"
    try:
        with open(f"/proc/{pid}/environ", "rb") as handle:
            raw = handle.read()
    except OSError as exc:
        return None, f"cannot read the environment of pid {pid}: {exc}"
    environ: dict[str, str] = {}
    for entry in raw.split(b"\0"):
        name, separator, value = entry.partition(b"=")
        if separator:
            environ[name.decode("utf-8", "replace")] = value.decode("utf-8", "replace")
    return environ, None
