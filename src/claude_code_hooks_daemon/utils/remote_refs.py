"""What a remote holds, from ONE bounded ``git ls-remote`` (issue #166).

A remote can hold a branch's commits under a namespace the default refspec never
fetches (``refs/archive/<name>``), so no remote-tracking ref shows them. The
explicit CLI commands (``branch-sweep``, ``delete-branch``) list the remote once
and accept a ref at, or descending from, a branch tip as proof the remote holds
the content. The inventory's hook paths never call this: they stay network-free.
The remote-delete proof (``core/remote_branch_proof.py``, used by the guard on a
``git push --delete`` and by ``branch-sweep --clean --remote``) lists through it
too, bounded to the branches it judges and under its own timeout.

A failed or timed-out listing carries its reason in ``failure`` and is never
proof.
"""

from __future__ import annotations

import os
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import Path

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.utils.ssh_agent import forwarded_agent_socket

_HEAD_LINE = "HEAD"
_PEELED_SUFFIX = "^{}"
_NO_PROMPT_ENV = {"GIT_TERMINAL_PROMPT": "0"}
_SSH_AUTH_SOCK = "SSH_AUTH_SOCK"
_SSH_AUTH_FAILURE_MARKERS = (
    "Permission denied",
    "Could not read from remote repository",
    "Host key verification failed",
)


@dataclass(frozen=True)
class RemoteRefs:
    """One remote's listing: ``(ref, sha)`` pairs, or why it could not be read."""

    remote: str
    refs: tuple[tuple[str, str], ...] = ()
    failure: str | None = None


def remote_git_env(extra: Mapping[str, str] | None = None) -> dict[str, str]:
    """The environment for a git call that touches a remote.

    Never prompts, carries ``extra``, and adds ``SSH_AUTH_SOCK`` only when the
    request being served forwarded a validated agent socket. Nothing else is ever
    taken from the peer, and the socket value is never logged.
    """
    env = {**_NO_PROMPT_ENV, **(extra or {})}
    socket = forwarded_agent_socket()
    if socket is not None:
        env[_SSH_AUTH_SOCK] = socket
    return env


def _missing_agent_hint(reason: str) -> str:
    """Name this process's missing ``SSH_AUTH_SOCK`` when an ssh auth failure may be caused by it.

    That process is the daemon for a hook, and the caller's own for a CLI verb, where
    restarting the daemon helps nothing: both ways on are given. Only the variable's NAME
    is reported, never a value.
    """
    if _SSH_AUTH_SOCK in os.environ or forwarded_agent_socket() is not None:
        return ""
    if not any(marker in reason for marker in _SSH_AUTH_FAILURE_MARKERS):
        return ""
    return (
        f" [the process that asked has no {_SSH_AUTH_SOCK}, so ssh cannot reach the agent. "
        "For a hooks-daemon command: set it in the shell that runs the command. For a message "
        "from a hook: restart the daemon from a shell that has it]"
    )


def parse_listing(stdout: str) -> tuple[tuple[str, str], ...]:
    """The ``(ref, sha)`` pairs of ``ls-remote`` output, without ``HEAD`` and peeled lines."""
    pairs: list[tuple[str, str]] = []
    for line in stdout.splitlines():
        sha, separator, ref = line.partition("\t")
        if separator and ref != _HEAD_LINE and not ref.endswith(_PEELED_SUFFIX):
            pairs.append((ref, sha))
    return tuple(pairs)


def list_remote_refs(
    repo: Path,
    remote: str,
    *,
    patterns: tuple[str, ...] = (),
    timeout: float = Timeout.GIT_LS_REMOTE,
) -> RemoteRefs:
    """List ``remote`` with one bounded ``ls-remote``; a failure is returned, not raised.

    ``patterns`` narrows the listing to those refs (the remote-delete proof lists
    only the branches it judges); ``timeout`` lets a hook-path caller keep its own
    shorter bound.
    """
    result = run_git(
        repo,
        "ls-remote",
        remote,
        *patterns,
        timeout=timeout,
        env=remote_git_env(),
    )
    if result.returncode != 0:
        reason = result.stderr.strip() or f"git ls-remote exited {result.returncode}"
        return RemoteRefs(remote, failure=reason + _missing_agent_hint(reason))
    return RemoteRefs(remote, refs=parse_listing(result.stdout))


def _exists_locally(repo: Path, sha: str) -> bool:
    return run_git(repo, "cat-file", "-e", f"{sha}^{{commit}}").returncode == 0


def _is_ancestor(repo: Path, tip: str, sha: str) -> bool:
    return run_git(repo, "merge-base", "--is-ancestor", tip, sha).returncode == 0


def holder_of(
    repo: Path, listing: RemoteRefs, tip: str, *, ignore: Collection[str] = ()
) -> str | None:
    """The remote ref that holds ``tip``, or None.

    A ref whose sha equals ``tip`` wins; otherwise a ref whose sha descends from
    it, which is checked only when that commit exists locally (an object this
    clone lacks cannot be shown to descend from ``tip``). Refs are tried in name
    order so the answer is stable. A ref named in ``ignore`` (a branch the same
    command deletes) never holds anything.
    """
    if listing.failure is not None:
        return None
    ordered = sorted((ref, sha) for ref, sha in listing.refs if ref not in ignore)
    for ref, sha in ordered:
        if sha == tip:
            return ref
    for ref, sha in ordered:
        if _exists_locally(repo, sha) and _is_ancestor(repo, tip, sha):
            return ref
    return None


class LazyRemoteRefs:
    """A listing made on first use, so a run that never needs the remote never asks.

    ``delete-branch`` of a merged branch and a sweep with nothing CONTAINED
    NOWHERE make no network call. The first ``resolve`` makes the one
    ``ls-remote`` and every later one reuses it.
    """

    def __init__(self, repo: Path, remote: str) -> None:
        self._repo = repo
        self._remote = remote
        self._listing: RemoteRefs | None = None

    @property
    def resolved(self) -> RemoteRefs | None:
        """The listing if one was made, else None."""
        return self._listing

    def resolve(self) -> RemoteRefs:
        """The listing, made on the first call."""
        if self._listing is None:
            self._listing = list_remote_refs(self._repo, self._remote)
        return self._listing


#: A listing already made, or one that will be made if (and only if) it is needed.
RemoteSource = RemoteRefs | LazyRemoteRefs


def resolve_source(source: RemoteSource) -> RemoteRefs:
    """The listing behind ``source``, making it now when it is lazy."""
    return source.resolve() if isinstance(source, LazyRemoteRefs) else source


def made_listing(source: RemoteSource | None) -> RemoteRefs | None:
    """The listing ``source`` produced, or None when none was ever made."""
    return source.resolved if isinstance(source, LazyRemoteRefs) else source
