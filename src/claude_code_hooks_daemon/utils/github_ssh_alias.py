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
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Final

from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import (
    GIT_TIMED_OUT,
    PROCESS_UNAVAILABLE,
    run_git,
    run_ssh_config,
)
from claude_code_hooks_daemon.utils.linear_shlex import split as split_words

logger = logging.getLogger(__name__)

GITHUB_HOST: Final[str] = "github.com"

#: ``ssh -G`` only prints the resolved config (no connection); this bounds a hung binary.
_SSH_CONFIG_TIMEOUT_SECONDS: Final[int] = 5
_HOSTNAME_KEY: Final[str] = "hostname"
_PORT_KEY: Final[str] = "port"
#: The ``ssh -G`` keys that route a connection through something other than the host.
_PROXY_KEYS: Final[tuple[str, ...]] = ("proxycommand", "proxyjump")
_READ_KEYS: Final[frozenset[str]] = frozenset({_HOSTNAME_KEY, _PORT_KEY, *_PROXY_KEYS})
#: Environment variables that replace the ssh program git runs.
_GIT_SSH_COMMAND_ENV: Final[str] = "GIT_SSH_COMMAND"
_GIT_SSH_ENV: Final[str] = "GIT_SSH"
_SSH_COMMAND_KEY: Final[str] = "core.sshCommand"
_SSH_PROGRAM: Final[str] = "ssh"
#: Characters ``sh -c`` would read as syntax or expand (git runs an override through it).
_SHELL_SYNTAX: Final[frozenset[str]] = frozenset("$`;|&<>(){}*?[#!\n")
#: ssh(1) options that take a value, and those that take none (OpenSSH).
_SSH_VALUE_LETTERS: Final[frozenset[str]] = frozenset("BbcDEeFIiJLlmOoPpQRSWw")
_SSH_FLAG_LETTERS: Final[frozenset[str]] = frozenset("46AaCfGgKkMNnqsTtVvXxYy")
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
    result = run_ssh_config(["ssh", "-G", host], timeout=_SSH_CONFIG_TIMEOUT_SECONDS)
    if result.returncode != 0:
        logger.warning(
            "ssh -G %s exited %d (%s), so the host stays as written, which gh refuses",
            host,
            result.returncode,
            result.stderr.strip()[:200],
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


@dataclass(frozen=True)
class _SshOptions:
    """The options git's ssh program hands to plain ``ssh`` (none without an override).

    ``source`` names the override they came from (empty for plain ``ssh``).
    """

    options: tuple[str, ...] = ()
    source: str = ""


def _ssh_on_path_problem(source: str, program: str) -> str | None:
    """Why ``program`` is not the ``ssh`` the proof runs (the one on PATH), else None.

    The proof asks ``ssh -G`` of the ``ssh`` on PATH, so a program that is any other
    file, even one named ``ssh``, may connect somewhere that answer does not describe.
    """
    if PurePosixPath(program).name != _SSH_PROGRAM:
        return f"{source} runs {program or 'nothing'}, not ssh"
    if program == _SSH_PROGRAM:
        return None
    on_path = shutil.which(_SSH_PROGRAM)
    try:
        same = on_path is not None and Path(program).samefile(on_path)
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason="a program that cannot be compared with PATH's ssh is not it (refused)",
            level=logging.INFO,
        )
        same = False
    return None if same else f"{source} runs {program}, which is not the ssh on PATH"


def _git_ssh_program(directory: Path | None) -> _SshOptions | str:
    """The ssh options git connects with, or why its ssh program cannot be seen through.

    Git picks its ssh program in this order: ``GIT_SSH_COMMAND``, ``core.sshCommand``,
    ``GIT_SSH``, then plain ``ssh``. An override that is plain ``ssh`` with options
    (:func:`_plain_ssh_options`) is honoured, so ``ssh -G`` is asked with those options;
    any other override would make ``ssh -G`` describe a connection git does not make.
    A repository whose ``core.sshCommand`` cannot be read is refused.
    """
    command = os.environ.get(_GIT_SSH_COMMAND_ENV)
    if command is not None:
        return _plain_ssh_options(_GIT_SSH_COMMAND_ENV, command)
    if directory is None:
        return "the repository is unknown, so core.sshCommand cannot be read"
    result = run_git(directory, "config", "--get", _SSH_COMMAND_KEY)
    if result.returncode == 0:
        return _plain_ssh_options(_SSH_COMMAND_KEY, result.stdout.rstrip("\n"))
    if result.returncode != _CONFIG_KEY_UNSET:
        return f"{_SSH_COMMAND_KEY} could not be read (git exited {result.returncode})"
    program = os.environ.get(_GIT_SSH_ENV)
    if program is None:
        return _SshOptions()
    # GIT_SSH names a program git runs directly, with no shell and no arguments.
    problem = _ssh_on_path_problem(_GIT_SSH_ENV, program)
    return problem if problem is not None else _SshOptions(source=_GIT_SSH_ENV)


def _plain_ssh_options(source: str, command: str) -> _SshOptions | str:
    """The options of ``command`` when it is plain ``ssh`` with options, else why not.

    Git runs the command through ``sh -c``, so text the shell would expand or treat as
    syntax is refused, and a word starting ``~`` is expanded as the shell would. The
    first word must be the ``ssh`` on PATH and every later word an ssh option or the
    value of one; a positional word would be a destination or a remote command. A jump
    host or a ``ProxyCommand`` spelled here is refused by name; one reached any other
    way is caught by :func:`resolve_ssh_host_for_proof` comparing ``ssh -G`` answers.
    """
    if not command.strip():
        return f"{source} is empty"
    if any(character in _SHELL_SYNTAX for character in command):
        return f"{source} holds shell syntax"
    try:
        words = [_shell_tilde(word) for word in split_words(command)]
    except ValueError:
        return f"{source} cannot be split into words"
    problem = _ssh_on_path_problem(source, words[0])
    if problem is not None:
        return problem
    options = words[1:]
    position = 0
    while position < len(options):
        word = options[position]
        problem = _ssh_option_problem(word, options[position + 1 : position + 2])
        if problem is not None:
            return f"{source} {problem}"
        position += 1 if _takes_attached_or_no_value(word) else 2
    return _SshOptions(tuple(options), source)


def _shell_tilde(word: str) -> str:
    """``word`` with a leading ``~`` expanded as ``sh`` would; any other word unchanged."""
    return str(Path(word).expanduser()) if word.startswith("~") else word


def _takes_attached_or_no_value(word: str) -> bool:
    """Does option ``word`` carry its value itself (or take none)?"""
    letters = word[1:]
    for index, letter in enumerate(letters):
        if letter in _SSH_VALUE_LETTERS:
            return index + 1 < len(letters)
    return True


def _ssh_option_problem(word: str, following: list[str]) -> str | None:
    """Why ssh option ``word`` (``following`` is the next word) cannot be seen through."""
    if not word.startswith("-") or word in ("-", "--"):
        return "names a destination or a command"
    letters = word[1:]
    for index, letter in enumerate(letters):
        if letter in _SSH_VALUE_LETTERS:
            attached = letters[index + 1 :]
            value = attached or (following[0] if following else None)
            if value is None:
                return f"ends without the value of -{letter}"
            return _option_value_problem(letter, value)
        if letter not in _SSH_FLAG_LETTERS:
            return f"uses -{letter}, which is not a known ssh option"
    return None


def _option_value_problem(letter: str, value: str) -> str | None:
    """Why ssh option ``-<letter> <value>`` changes where ssh connects, else None."""
    if letter == "J":
        return "sets a jump host"
    if letter != "o":
        return None
    key, _, setting = value.replace("=", " ", 1).partition(" ")
    if key.lower() == "proxycommand" and setting.strip().lower() != "none":
        return "sets ProxyCommand"
    if key.lower() == "proxyjump" and setting.strip().lower() != "none":
        return "sets a jump host"
    return None


def _ssh_resolved(
    host: str,
    ssh_config_file: Path | None,
    user: str | None = None,
    port: str | None = None,
    options: tuple[str, ...] = (),
) -> _Resolved | RefusedHost:
    """What ``ssh -G`` resolves for ``host``, or a :class:`RefusedHost` saying why not.

    ``user`` and ``port`` are the ones the remote URL names: git hands them to ssh, and a
    ``Match user`` block or a ``Port`` setting decides on them. ``options`` are the ones
    git's ssh override passes ahead of them, so ``-o HostName=`` or ``-F`` there count.
    """
    argv = ["ssh"]
    if ssh_config_file is not None:
        argv += ["-F", str(ssh_config_file)]
    argv += [*options, "-G"]
    if user is not None:
        argv += ["-l", user]
    if port is not None:
        argv += ["-p", port]
    argv += ["--", host]
    result = run_ssh_config(argv, timeout=_SSH_CONFIG_TIMEOUT_SECONDS)
    if result.returncode in (GIT_TIMED_OUT, PROCESS_UNAVAILABLE):
        logger.warning(
            "ssh -G could not run (%s), so the host is refused as unjudgeable", result.stderr
        )
        if result.returncode == GIT_TIMED_OUT:
            return RefusedHost("ssh -G timed out")
        error_type = result.stderr.partition(":")[0]
        return RefusedHost(f"ssh could not be run ({error_type})")
    if result.returncode != 0:
        return _refuse(host, f"ssh -G exited {result.returncode}")
    values: dict[str, str] = {}
    for line in result.stdout.splitlines():
        key, _, value = line.partition(" ")
        if key.lower() in _READ_KEYS:
            values.setdefault(key.lower(), value.strip())
    hostname, port = values.get(_HOSTNAME_KEY, ""), values.get(_PORT_KEY, "")
    if not hostname or not port.isdigit():
        return _refuse(host, "ssh -G gave no readable hostname and port")
    proxy = tuple(values.get(key, "") for key in _PROXY_KEYS)
    return _Resolved(hostname.lower(), int(port), proxy)


@dataclass(frozen=True)
class _Resolved:
    """What ``ssh -G`` resolved: the host, its port, and how ssh reaches it (proxies)."""

    hostname: str
    port: int
    proxy: tuple[str, ...]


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
    ``github.com`` and reads as it. An ssh program override (``GIT_SSH_COMMAND``,
    ``core.sshCommand``, ``GIT_SSH``) that is plain ``ssh`` with options is asked with
    those options (GitHub #909: a deploy key); any other override, a missing or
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
    program = _git_ssh_program(directory)
    if isinstance(program, str):
        return _refuse(host, program)
    resolved = _ssh_resolved(host, ssh_config_file, user, port, program.options)
    if isinstance(resolved, RefusedHost):
        return resolved
    if program.options:
        # An override may route ssh through a proxy however it is spelled (a quoted
        # `-o`, a `-F` config): ssh's own answer is compared with the one without it.
        baseline = _ssh_resolved(host, ssh_config_file, user, port)
        if isinstance(baseline, RefusedHost):
            return baseline
        if resolved.proxy != baseline.proxy:
            return _refuse(host, f"{program.source} changes the proxy ssh connects through")
    hostname = resolved.hostname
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
