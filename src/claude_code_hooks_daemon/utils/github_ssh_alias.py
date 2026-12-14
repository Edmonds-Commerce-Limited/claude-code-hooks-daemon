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
import os
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import run_git

logger = logging.getLogger(__name__)

GITHUB_HOST: Final[str] = "github.com"

#: ``ssh -G`` only prints the resolved config (no connection); this bounds a hung binary.
_SSH_CONFIG_TIMEOUT_SECONDS: Final[int] = 5
_HOSTNAME_KEY: Final[str] = "hostname"
_PORT_KEY: Final[str] = "port"
#: Environment variables that replace the ssh program git runs.
_SSH_OVERRIDE_ENV: Final[tuple[str, ...]] = ("GIT_SSH_COMMAND", "GIT_SSH")
_SSH_COMMAND_KEY: Final[str] = "core.sshCommand"
#: ``git config --get`` exits with this when the key is not set.
_CONFIG_KEY_UNSET: Final[int] = 1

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


@dataclass(frozen=True)
class ProvenHost:
    """The lowercased host an ssh remote really reaches."""

    host: str


@dataclass(frozen=True)
class RefusedHost:
    """An ssh host that cannot be judged, and why; a delete proof built on it refuses."""

    reason: str


def _refuse(host: str, why: str) -> RefusedHost:
    """Log why ``host`` cannot be judged and return the refusal that carries the reason."""
    logger.info("ssh host %s is not judgeable for a delete proof: %s", host, why)
    return RefusedHost(why)


def _git_ssh_override(directory: Path | None) -> str | None:
    """Why git may not reach its ssh host through plain ``ssh``, or None when it does.

    ``GIT_SSH_COMMAND``, ``GIT_SSH`` and ``core.sshCommand`` each replace the ssh
    program git runs, so ``ssh -G`` would describe a connection git does not make.
    A repository whose ``core.sshCommand`` cannot be read counts as set.
    """
    for name in _SSH_OVERRIDE_ENV:
        if name in os.environ:
            return f"{name} is set in the environment"
    if directory is None:
        return "the repository is unknown, so core.sshCommand cannot be read"
    result = run_git(directory, "config", "--get", _SSH_COMMAND_KEY)
    if result.returncode == _CONFIG_KEY_UNSET:
        return None
    if result.returncode == 0:
        return f"{_SSH_COMMAND_KEY} is set"
    return f"{_SSH_COMMAND_KEY} could not be read (git exited {result.returncode})"


def _ssh_resolved(
    host: str, ssh_config_file: Path | None, user: str | None = None, port: str | None = None
) -> tuple[str, int] | RefusedHost:
    """``(hostname, port)`` of ``ssh -G`` for ``host``, or a :class:`RefusedHost` saying why not.

    ``user`` and ``port`` are the ones the remote URL names: git hands them to ssh, and a
    ``Match user`` block or a ``Port`` setting decides on them.
    """
    argv = ["ssh"]
    if ssh_config_file is not None:
        argv += ["-F", str(ssh_config_file)]
    argv.append("-G")
    if user is not None:
        argv += ["-l", user]
    if port is not None:
        argv += ["-p", port]
    argv += ["--", host]
    try:
        result = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=_SSH_CONFIG_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log_and_continue(
            logger, exc, reason="ssh -G could not run, so the host is refused as unjudgeable"
        )
        if isinstance(exc, subprocess.TimeoutExpired):
            return RefusedHost("ssh -G timed out")
        return RefusedHost(f"ssh could not be run ({type(exc).__name__})")
    if result.returncode != 0:
        return _refuse(host, f"ssh -G exited {result.returncode}")
    values: dict[str, str] = {}
    for line in result.stdout.splitlines():
        key, _, value = line.partition(" ")
        if key.lower() in (_HOSTNAME_KEY, _PORT_KEY):
            values.setdefault(key.lower(), value.strip())
    hostname, port = values.get(_HOSTNAME_KEY, ""), values.get(_PORT_KEY, "")
    if not hostname or not port.isdigit():
        return _refuse(host, "ssh -G gave no readable hostname and port")
    return hostname.lower(), int(port)


def resolve_ssh_host_for_proof(
    host: str,
    *,
    directory: Path | None,
    ssh_config_file: Path | None = None,
    user: str | None = None,
    port: str | None = None,
) -> ProvenHost | RefusedHost:
    """The host an ssh remote really reaches, for a delete proof; a refusal names why not.

    Fail closed. The host is read from ``ssh -G`` (the config as ssh itself resolves
    it: no alias idiom is trusted), so ``Host github.com-work`` with a ``HostName``
    elsewhere is that other host. ``ssh.github.com`` is GitHub's own address for
    ``github.com`` and reads as it. A repository or environment that replaces the ssh
    program (``core.sshCommand``, ``GIT_SSH_COMMAND``, ``GIT_SSH``), a missing or
    timed-out ``ssh`` and an answer without a hostname and port all return a
    :class:`RefusedHost`. ``user`` and ``port`` are the ones the URL names (None: it names
    none), passed to ``ssh -G`` as git's ssh gets them. ``ssh_config_file`` is a seam for
    ``ssh -F``.
    """
    if not host or host.startswith("-"):
        return _refuse(host, "not a plain host name")
    if user is not None and (not user or user.startswith("-")):
        return _refuse(host, "not a plain user name")
    if port is not None and not port.isdigit():
        return _refuse(host, "not a numeric port")
    override = _git_ssh_override(directory)
    if override is not None:
        return _refuse(host, override)
    resolved = _ssh_resolved(host, ssh_config_file, user, port)
    if isinstance(resolved, RefusedHost):
        return resolved
    hostname, _port = resolved
    return ProvenHost(GITHUB_HOST if hostname == GITHUB_SSH_OVER_HTTPS_HOST else hostname)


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
