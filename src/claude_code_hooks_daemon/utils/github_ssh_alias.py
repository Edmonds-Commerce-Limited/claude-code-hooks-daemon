"""The ssh hosts that name GitHub itself (ledger N772).

An account with several GitHub keys commonly gives each one an ssh config
``Host github.com-<suffix>`` entry whose ``HostName`` is ``github.com``, and clones
with ``git@github.com-<suffix>:owner/repo.git``. The alias is resolved by ssh, so it
reaches GitHub; ``gh -R`` and any host comparison must read it as ``github.com``.
GitHub also documents ``ssh.github.com`` (ssh over port 443) as an address of
``github.com``, so it names ``github.com`` too.

:func:`resolve_ssh_host_alias` recognises only the ``github.com-<suffix>`` idiom and
reads no config. Any other ssh config alias (``github-work``, ``work``) names whatever
its ``HostName`` says: :func:`resolve_ssh_config_host` reads that from ``ssh -G`` (config
only, no connection). A host neither can tell is returned as written (lowercased):
where it is used as a host gh fails closed on it, and where it is compared it is not
taken for GitHub.

Only ssh-style remote URLs (scp form and ``ssh://``) go through ssh config, so only
callers parsing those forms apply this.
"""

from __future__ import annotations

import logging
import re
import subprocess
from collections.abc import Callable
from typing import Final

from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue

logger = logging.getLogger(__name__)

GITHUB_HOST: Final[str] = "github.com"

#: ``ssh -G`` only prints the resolved config (no connection); this bounds a hung binary.
_SSH_CONFIG_TIMEOUT_SECONDS: Final[int] = 5
_HOSTNAME_KEY: Final[str] = "hostname"

#: GitHub's documented ssh-over-HTTPS-port host, and the one port it is reached on.
GITHUB_SSH_OVER_HTTPS_HOST: Final[str] = "ssh.github.com"
GITHUB_SSH_OVER_HTTPS_PORT: Final[str] = "443"

#: The two ``HostName`` values that reach GitHub, compared exactly (a ``HostName`` that is
#: itself a ``github.com-<suffix>`` idiom is not an address and does not name GitHub).
_GITHUB_HOSTNAMES: Final[frozenset[str]] = frozenset({GITHUB_HOST, GITHUB_SSH_OVER_HTTPS_HOST})

#: ``github.com-`` followed by a non-empty suffix of letters, digits, ``.``, ``-``, ``_``.
_ALIAS: Final[re.Pattern[str]] = re.compile(r"github\.com-[A-Za-z0-9._-]+")


def resolve_ssh_host_alias(host: str) -> str:
    """``github.com`` for an ssh host that names GitHub, else ``host`` lowercased.

    Host names are case-insensitive and gh lowercases them, so the host is matched
    lowercased. A ``github.com-<suffix>`` alias and ``ssh.github.com`` name GitHub.
    """
    host = host.lower()
    if _ALIAS.fullmatch(host):
        return GITHUB_HOST
    if host == GITHUB_SSH_OVER_HTTPS_HOST:
        return GITHUB_HOST
    return host


def ssh_config_hostname(host: str) -> str | None:
    """The lowercased ``hostname`` ssh's config gives ``host``, or None when unreadable.

    Runs ``ssh -G <host>``, which prints the resolved configuration and opens no
    connection. A missing ``ssh``, a timeout or a non-zero exit reads as None.
    """
    try:
        result = subprocess.run(
            ["ssh", "-G", host],
            capture_output=True,
            text=True,
            timeout=_SSH_CONFIG_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log_and_continue(
            logger,
            exc,
            reason="an unreadable ssh config leaves the host as written, which gh refuses",
        )
        return None
    if result.returncode != 0:
        log_and_continue(
            logger,
            subprocess.CalledProcessError(result.returncode, result.args, stderr=result.stderr),
            reason=f"ssh -G {host} exited {result.returncode} ({result.stderr.strip()[:200]}), "
            "so the host stays as written, which gh refuses",
        )
        return None
    for line in result.stdout.splitlines():
        key, _, value = line.partition(" ")
        if key.lower() == _HOSTNAME_KEY and value.strip():
            return value.strip().lower()
    return None


def resolve_ssh_config_host(
    host: str, *, hostname_of: Callable[[str], str | None] = ssh_config_hostname
) -> str:
    """:func:`resolve_ssh_host_alias`, then the ssh config's ``HostName`` for any other alias.

    A host the idiom already settles (or ``github.com`` itself) needs no lookup. For any
    other name, ``hostname_of`` (``ssh -G`` by default) says what the alias reaches; when
    that is GitHub the host is ``github.com``. Anything unreadable keeps the host as written.
    """
    resolved = resolve_ssh_host_alias(host)
    if resolved == GITHUB_HOST:
        return resolved
    configured = hostname_of(resolved)
    if configured is not None and configured.lower() in _GITHUB_HOSTNAMES:
        return GITHUB_HOST
    return resolved
