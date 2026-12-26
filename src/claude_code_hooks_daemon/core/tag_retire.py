"""May a local tag go? Only when it holds nothing the default branch lacks (GitHub #957).

A tag can hold a detached worktree's commit until it is reviewed. It is retired when one of
these is shown, each against the LIVE remote (``git ls-remote``), never a tracking ref alone:

* its commit is on the default branch, or on a declared integration line;
* merging it, and each commit the default branch lacks, into the default branch leaves the
  default branch's tree as it is. The tip alone would not show work a later commit took back.

A tag the remote has too is published and never a candidate. In a repository with no remote
the local default branch is the measure.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.config.models import BRANCH_DEFAULT_AUTO, BranchesConfig
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core.branch_delete_decision import (
    TAGS_PREFIX,
    has_no_remote,
    live_read_run,
    read_live_remote,
    read_live_tags,
)
from claude_code_hooks_daemon.utils.git_repo import HEADS_PREFIX, run_git

_DRIVER_KEYS: Final[str] = r"^merge\..*\.driver$"
_UNION_DRIVER: Final[str] = "merge.union.driver"
#: ``git config --get-regexp`` exits with this when no key matches.
_NO_SUCH_KEY: Final[int] = 1
_LOCAL_DEFAULTS: Final[tuple[str, ...]] = ("main", "master")


@dataclass(frozen=True)
class TagDecision:
    """The verdict on one tag.

    Attributes:
        name: The bare tag name.
        allowed: True when it may be removed.
        object_id: What the tag ref names (the tag object of an annotated tag); the removal
            is made only while it still does, and a tag of the same name on it restores it.
        commit: The commit the tag points to.
        holder: The branch that proved it.
        proof: The proof in words, when allowed.
        refusal: Why not, when not allowed.
        remaining: The commits the default branch lacks, newest first, when nothing holds them.
    """

    name: str
    allowed: bool = False
    object_id: str = ""
    commit: str = ""
    holder: str = ""
    proof: str = ""
    refusal: str | None = None
    remaining: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Holder:
    """A branch that may prove a tag, at the commit the proof reads."""

    name: str
    tip: str


class _Unreadable(Exception):
    """The branches a proof needs could not be read."""


def _rev(repo: Path, revision: str) -> str | None:
    done = run_git(repo, "rev-parse", "--verify", "--quiet", revision, timeout=Timeout.GIT_CONTEXT)
    return done.stdout.strip() or None if done.returncode == 0 else None


def _local_holder(repo: Path, config: BranchesConfig) -> _Holder:
    """The default branch of a repository with no remote."""
    names = _LOCAL_DEFAULTS if config.default == BRANCH_DEFAULT_AUTO else (config.default,)
    found = [_Holder(name, tip) for name in names if (tip := _rev(repo, f"{HEADS_PREFIX}{name}"))]
    if len(found) != 1:
        raise _Unreadable(
            "this repository has no remote and no single default branch: set branches.default"
        )
    return found[0]


def _holders(repo: Path, config: BranchesConfig) -> Iterator[_Holder]:
    """The default branch, then each integration line whose live tip was fetched.

    Raises:
        _Unreadable: When the remote or its default branch cannot be read here.
    """
    if has_no_remote(repo):
        yield _local_holder(repo, config)
        return
    remote = config.remote
    live = read_live_remote(repo, remote)
    if live is None:
        raise _Unreadable(f"{remote} could not be read")
    default = live.default if config.default == BRANCH_DEFAULT_AUTO else config.default
    if default is None or default not in live.heads:
        raise _Unreadable(f"{remote} names no default branch")
    if _rev(repo, f"refs/remotes/{remote}/{default}") != live.heads[default]:
        raise _Unreadable(f"{default} has moved on {remote}: run `git fetch {remote}` first")
    yield _Holder(default, live.heads[default])
    for name, tip in sorted(live.heads.items()):
        declared = any(fnmatchcase(name, pattern) for pattern in config.integration_lines)
        if declared and name != default and _rev(repo, f"refs/remotes/{remote}/{name}") == tip:
            yield _Holder(name, tip)


def _holds(repo: Path, holder: _Holder, commit: str) -> bool:
    done = run_git(
        repo, "merge-base", "--is-ancestor", commit, holder.tip, timeout=Timeout.GIT_CONTEXT
    )
    return done.returncode == 0


def _without_merge_drivers(repo: Path) -> list[str] | None:
    """Git options under which a merge driver ends in a conflict, or None when unreadable.

    A driver can keep one side and call that a clean merge, so its word proves nothing. A
    configured driver goes before the built-in one of its name, so ``union`` is covered too.
    """
    listed = run_git(
        repo,
        "config",
        "--null",
        "--name-only",
        "--get-regexp",
        _DRIVER_KEYS,
        timeout=Timeout.GIT_CONTEXT,
    )
    if listed.returncode not in (0, _NO_SUCH_KEY):
        return None
    keys = {_UNION_DRIVER, *(key for key in listed.stdout.split("\0") if key)}
    if any("=" in key for key in keys):
        return None
    return [word for key in sorted(keys) for word in ("-c", f"{key}=false")]


def _merge_changes_nothing(repo: Path, options: list[str], holder: _Holder, commit: str) -> bool:
    """Whether a clean merge of ``commit`` into ``holder`` has the holder's own tree."""
    made = run_git(
        repo,
        *options,
        "merge-tree",
        "--write-tree",
        "--no-messages",
        holder.tip,
        commit,
        timeout=Timeout.GIT_CONTEXT,
    )
    tree = _rev(repo, f"{holder.tip}^{{tree}}")
    return made.returncode == 0 and tree is not None and made.stdout.split()[:1] == [tree]


def judge_tag(repo: Path, name: str, config: BranchesConfig) -> TagDecision:
    """Whether the local tag ``name`` holds nothing the default branch lacks."""
    object_id = _rev(repo, f"{TAGS_PREFIX}{name}") if name else None
    if object_id is None:
        return TagDecision(name, refusal=f"there is no local tag `{name}`")
    commit = _rev(repo, f"{object_id}^{{commit}}")
    if commit is None:
        return TagDecision(name, object_id=object_id, refusal="it does not point to a commit")

    def refused(why: str, remaining: tuple[str, ...] = ()) -> TagDecision:
        return TagDecision(
            name, object_id=object_id, commit=commit, refusal=why, remaining=remaining
        )

    def proven(holder: _Holder, proof: str) -> TagDecision:
        return TagDecision(
            name,
            allowed=True,
            object_id=object_id,
            commit=commit,
            holder=holder.name,
            proof=proof,
        )

    with live_read_run():
        try:
            holders = list(_holders(repo, config))
        except _Unreadable as problem:
            return refused(str(problem))
        if not has_no_remote(repo):
            published = read_live_tags(repo, config.remote)
            if published is None:
                return refused(f"the tags of {config.remote} could not be read")
            if name in published:
                return refused(f"it is published on {config.remote}")
    for holder in holders:
        if _holds(repo, holder, commit):
            return proven(holder, f"its commit is on {holder.name}")
    default = holders[0]
    listed = run_git(repo, "rev-list", commit, f"^{default.tip}", timeout=Timeout.GIT_CONTEXT)
    if listed.returncode != 0:
        return refused(f"git could not list what {default.name} lacks")
    remaining = tuple(listed.stdout.split())
    options = _without_merge_drivers(repo)
    if options is not None and all(
        _merge_changes_nothing(repo, options, default, held) for held in remaining
    ):
        return proven(default, f"merging it into {default.name} changes nothing")
    count = f"{len(remaining)} commit{'' if len(remaining) == 1 else 's'}"
    return refused(f"it holds {count} {default.name} lacks", remaining)


def retire_tag(repo: Path, decision: TagDecision) -> str | None:
    """Remove the tag while it still names what was proven; git's words when it does not go.

    Raises:
        ValueError: When ``decision`` did not allow it.
    """
    if not decision.allowed:
        raise ValueError(f"the tag {decision.name} is not proven")
    gone = run_git(
        repo,
        "update-ref",
        "--no-deref",
        "-d",
        f"{TAGS_PREFIX}{decision.name}",
        decision.object_id,
        timeout=Timeout.GIT_CONTEXT,
    )
    if gone.returncode == 0:
        return None
    return gone.stderr.strip() or f"git exited {gone.returncode}"
