"""Single-branch mode's ephemeral sub-agent branches (Plan 00654).

In ``branches.mode: single-branch`` the only branch besides the default one is
the branch the daemon's WorktreeCreate handler makes for an ``isolation:
worktree`` sub-agent. Its identity is the creator record that handler writes
(route ``worktree_create``, see :mod:`core.branch_records`), never the name
shape, so a hand-typed ``git worktree add -b agent-x`` is not one of them.

Such a branch is local and never pushed. It is LANDED once the default branch
holds its tip (a fast-forward or a true merge), LIVE while it is unlanded inside
``branches.ephemeral_ttl_hours``, and EXPIRED after that: an expired branch blocks
the next sub-agent worktree until it is landed or evacuated.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core.branch_records import (
    CREATED_KEY,
    ROUTE_KEY,
    WORKTREE_CREATE_ROUTE,
    creator_route,
)
from claude_code_hooks_daemon.utils.git_repo import branch_ref, run_git
from claude_code_hooks_daemon.utils.git_sync import resolve_default_branch

if TYPE_CHECKING:
    from claude_code_hooks_daemon.config.models import BranchesConfig

logger = logging.getLogger(__name__)

EPHEMERAL_LANDED: Final[str] = "landed"
EPHEMERAL_LIVE: Final[str] = "live"
EPHEMERAL_EXPIRED: Final[str] = "expired"

#: How a named branch is avoided in single-branch mode (the creation deny's fix).
SINGLE_BRANCH_FIX: Final[str] = (
    "commit on the default branch and push it; for parallel work dispatch a sub-agent "
    'with `isolation: "worktree"`, whose branch the daemon makes and lands'
)
#: How an expired ephemeral branch is cleared (the creation deny's fix).
EPHEMERAL_EXPIRED_FIX: Final[str] = (
    "land each listed branch on the default branch (a fast-forward or a true merge) and "
    "remove its worktree, or evacuate it and delete it; only then dispatch the next one"
)

_SECONDS_PER_HOUR: Final[int] = 3600
_BRANCH_PREFIX: Final[str] = "branch."
_ROUTE_SUFFIX: Final[str] = "." + ROUTE_KEY.lower()


@dataclass(frozen=True)
class EphemeralBranch:
    """A daemon-made sub-agent worktree branch and its creation time (None if unrecorded)."""

    name: str
    created: float | None


def _created(repo: Path, name: str) -> float | None:
    result = run_git(repo, "config", "--get", f"branch.{name}.{CREATED_KEY}")
    if result.returncode != 0:
        return None
    try:
        return float(result.stdout.strip())
    except ValueError:
        logger.warning("single_branch: %s has an unreadable creation time", name)
        return None


def local_branch_exists(repo: Path, name: str) -> bool:
    """Whether ``refs/heads/<name>`` exists in ``repo``."""
    return run_git(repo, "show-ref", "--verify", "--quiet", branch_ref(name)).returncode == 0


def ephemeral_branches(repo: Path) -> list[EphemeralBranch]:
    """Every existing branch the WorktreeCreate handler recorded, in name order.

    git lower-cases the variable part of a key in ``--get-regexp`` output and
    keeps the branch name as written, so the name is the key between the
    ``branch.`` prefix and the route suffix.
    """
    result = run_git(repo, "config", "--get-regexp", r"^branch\..*\.hooksdaemonroute$")
    if result.returncode != 0:
        return []
    names: list[str] = []
    for line in result.stdout.splitlines():
        key, _, value = line.partition(" ")
        if value.strip() != WORKTREE_CREATE_ROUTE or not key.endswith(_ROUTE_SUFFIX):
            continue
        name = key[len(_BRANCH_PREFIX) : -len(_ROUTE_SUFFIX)]
        if name and local_branch_exists(repo, name):
            names.append(name)
    return [EphemeralBranch(name, _created(repo, name)) for name in sorted(set(names))]


def is_ephemeral(repo: Path, name: str) -> bool:
    """Whether ``name`` was made by the WorktreeCreate handler (an unreadable record is no)."""
    try:
        return creator_route(repo, name) == WORKTREE_CREATE_ROUTE
    except RuntimeError as exc:
        logger.warning("single_branch: creator record of %s unreadable: %s", name, exc)
        return False


def is_landed(repo: Path, name: str, default: str | None) -> bool:
    """Whether the default branch holds ``name``'s tip; an unknown default is no."""
    if default is None:
        return False
    result = run_git(repo, "merge-base", "--is-ancestor", branch_ref(name), branch_ref(default))
    return result.returncode == 0


def _state(
    repo: Path,
    config: BranchesConfig,
    branch: EphemeralBranch,
    default: str | None,
    now: float,
) -> str:
    if is_landed(repo, branch.name, default):
        return EPHEMERAL_LANDED
    if branch.created is None:
        return EPHEMERAL_EXPIRED
    ttl = config.ephemeral_ttl_hours * _SECONDS_PER_HOUR
    return EPHEMERAL_LIVE if now - branch.created <= ttl else EPHEMERAL_EXPIRED


def ephemeral_state(
    repo: Path, config: BranchesConfig, name: str, *, now: float | None = None
) -> str:
    """``landed``, ``live`` or ``expired`` for one ephemeral branch.

    A branch whose creation time is unrecorded has no TTL to be inside, so an
    unlanded one is expired.
    """
    branch = EphemeralBranch(name, _created(repo, name))
    default = resolve_default_branch(config, repo)
    return _state(repo, config, branch, default, time.time() if now is None else now)


def expired_lines(branches: list[EphemeralBranch]) -> list[str]:
    """One line per expired, unlanded ephemeral branch, for a deny or a report."""
    return [
        f"{branch.name}: sub-agent worktree branch past branches.ephemeral_ttl_hours, "
        "not landed on the default branch"
        for branch in branches
    ]


def stray_branches(repo: Path, config: BranchesConfig) -> list[str]:
    """Local branches that are neither the default nor a daemon-made ephemeral branch.

    In single-branch mode each one is a violation of the workflow. An unresolvable
    default branch, or a repository git cannot read, names none: the sweep cannot
    tell a stray branch from the default one without it.
    """
    default = resolve_default_branch(config, repo)
    if default is None:
        logger.debug("single_branch: default branch unresolved; no stray branch reported")
        return []
    result = run_git(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads")
    if result.returncode != 0:
        return []
    ephemeral = {branch.name for branch in ephemeral_branches(repo)}
    return sorted(
        name
        for name in result.stdout.splitlines()
        if name and name != default and name not in ephemeral
    )


def sweep_lines(repo: Path, config: BranchesConfig, *, now: float | None = None) -> list[str]:
    """The single-branch SessionStart report: stray branches, then expired ephemeral ones.

    Empty outside single-branch mode and when every branch is the default or a
    live or landed ephemeral branch.
    """
    if not config.is_single_branch:
        return []
    strays = [
        f"{name}: named branch in a single-branch repository "
        f"[{RuleID.BRANCH_SINGLE_BRANCH_MODE}]; fix: {SINGLE_BRANCH_FIX}"
        for name in stray_branches(repo, config)
    ]
    expired = [
        f"{line} [{RuleID.BRANCH_EPHEMERAL_EXPIRED}]; fix: {EPHEMERAL_EXPIRED_FIX}"
        for line in expired_lines(expired_unlanded(repo, config, now=now))
    ]
    return [*strays, *expired]


def expired_unlanded(
    repo: Path, config: BranchesConfig, *, now: float | None = None
) -> list[EphemeralBranch]:
    """The ephemeral branches past their TTL and not landed; none outside single-branch mode."""
    if not config.is_single_branch:
        return []
    moment = time.time() if now is None else now
    default = resolve_default_branch(config, repo)
    return [
        branch
        for branch in ephemeral_branches(repo)
        if _state(repo, config, branch, default, moment) == EPHEMERAL_EXPIRED
    ]
