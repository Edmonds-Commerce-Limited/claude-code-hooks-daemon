"""Ephemeral sub-agent branches of a single-branch repository (Plan 00654).

In ``branches.mode: single-branch`` the only branches allowed are the ones the
daemon's WorktreeCreate handler makes for an ``isolation: worktree`` sub-agent.
Such a branch is local, lives for ``branches.ephemeral_ttl_hours``, and must land
on the default branch with a true merge (``git merge --no-ff``;
``ancestry_preserving_merge`` refuses a fast-forward landing) before it is deleted with
its worktree.

Identity is the creator record WorktreeCreate writes (route ``worktree_create``
and its creation time in :mod:`branch_records`), never a name pattern: a branch
typed by hand with an agent-shaped name is not ephemeral.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.constants import Timeout
from claude_code_hooks_daemon.core.branch_records import (
    CREATED_KEY,
    ROUTE_KEY,
    WORKTREE_CREATE_ROUTE,
    creator_route,
)
from claude_code_hooks_daemon.utils.git_repo import branch_ref, run_git

#: ``git config`` exit status for "no such key".
_CONFIG_KEY_ABSENT: Final[int] = 1

_SECONDS_PER_HOUR: Final[float] = 3600.0


@dataclass(frozen=True)
class EphemeralBranch:
    """A daemon-made sub-agent branch and its creation time (unix seconds)."""

    name: str
    created: float


def _config_values(repo: Path, key: str) -> dict[str, str]:
    """``{branch: value}`` for every ``branch.<name>.<key>``; RuntimeError when git fails."""
    pattern = rf"^branch\..*\.{key.lower()}$"
    result = run_git(repo, "config", "--get-regexp", pattern, timeout=Timeout.GIT_CONTEXT)
    if result.returncode == _CONFIG_KEY_ABSENT:
        return {}
    if result.returncode != 0:
        raise RuntimeError(f"git config --get-regexp failed: {result.stderr.strip()}")
    prefix, suffix = "branch.", f".{key.lower()}"
    values: dict[str, str] = {}
    for line in result.stdout.splitlines():
        config_key, _, value = line.partition(" ")
        if config_key.startswith(prefix) and config_key.endswith(suffix):
            values[config_key[len(prefix) : -len(suffix)]] = value
    return values


def _exists(repo: Path, name: str) -> bool:
    found = run_git(
        repo, "show-ref", "--verify", "--quiet", branch_ref(name), timeout=Timeout.GIT_CONTEXT
    )
    return found.returncode == 0


def is_ephemeral(repo: Path, name: str) -> bool:
    """Whether ``name`` carries WorktreeCreate's creator record.

    Raises:
        RuntimeError: git could not read the config.
    """
    return creator_route(repo, name) == WORKTREE_CREATE_ROUTE


def ephemeral_branches(repo: Path) -> tuple[EphemeralBranch, ...]:
    """Every existing branch WorktreeCreate made, sorted by name.

    A record whose creation time is unreadable counts as created at 0, so it is
    judged expired rather than forgotten.

    Raises:
        RuntimeError: git could not read the config.
    """
    routes = _config_values(repo, ROUTE_KEY)
    created = _config_values(repo, CREATED_KEY)
    found: list[EphemeralBranch] = []
    for name in sorted(routes):
        if routes[name] != WORKTREE_CREATE_ROUTE or not _exists(repo, name):
            continue
        stamp = created.get(name, "")
        found.append(EphemeralBranch(name, float(stamp) if stamp.isdigit() else 0.0))
    return tuple(found)


def landed(repo: Path, name: str, default: str) -> bool:
    """Whether every commit of ``name`` is on ``default`` (an unreadable answer is False)."""
    result = run_git(
        repo,
        "merge-base",
        "--is-ancestor",
        branch_ref(name),
        branch_ref(default),
        timeout=Timeout.GIT_CONTEXT,
    )
    return result.returncode == 0


def expired_unlanded(
    repo: Path, default: str, *, ttl_hours: int, now: float
) -> tuple[EphemeralBranch, ...]:
    """The ephemeral branches older than ``ttl_hours`` that have not landed on ``default``.

    Raises:
        RuntimeError: git could not read the config.
    """
    limit = ttl_hours * _SECONDS_PER_HOUR
    return tuple(
        branch
        for branch in ephemeral_branches(repo)
        if now - branch.created > limit and not landed(repo, branch.name, default)
    )
