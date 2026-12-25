"""The commits of a branch that a branch of another configured remote holds (GitHub #1127).

A removal vote lists what the branch alone holds. In a fork that merges its upstream, most of
that is the upstream's work: it stays where it is when the branch goes. Such commits are left
out of the vote's list, with their count and the ref that holds them.

The rules are narrow. Only a remote configured in this repository counts, and only a branch
whose tracking ref equals the tip the remote reports live, now. A copy of the judged branch
itself never counts. A remote that cannot be read holds nothing, so everything is listed. None
of this proves that a branch may be removed: it only shortens what the vote lists.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core.branch_delete_decision import read_live_remote
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.utils.load_scaling import scaled_timeout

logger = logging.getLogger(__name__)

_REMOTES: Final[str] = "refs/remotes/"
#: Refs named per vote. What only further refs hold stays listed.
MAX_HOLDERS: Final[int] = 5


@dataclass(frozen=True)
class UpstreamHold:
    """One tracking ref, the commit it was at, and how many commits it holds for the branch."""

    ref: str
    sha: str
    commits: int

    def to_dict(self) -> dict[str, Any]:
        return {"ref": self.ref, "sha": self.sha, "commits": self.commits}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> UpstreamHold:
        """The hold a record states; raises ValueError for any other shape."""
        ref, sha, commits = data.get("ref"), data.get("sha"), data.get("commits")
        if not isinstance(ref, str) or not isinstance(sha, str) or type(commits) is not int:
            raise ValueError("an upstream hold needs a ref, a sha and a count of commits")
        return cls(ref, sha, commits)


def _git(repo: Path, *args: str) -> str | None:
    """The output of git, or None when it did not answer."""
    budget = scaled_timeout(Timeout.GIT_CONTEXT, Timeout.GIT_WORKTREE_LISTING_MAX)
    result = run_git(repo, *args, timeout=budget)
    return result.stdout if result.returncode == 0 else None


def other_remotes(repo: Path, own: str) -> tuple[str, ...]:
    """The remotes configured in ``repo`` besides ``own``, the project's own."""
    return tuple(name for name in (_git(repo, "remote") or "").splitlines() if name != own)


def _live_refs(repo: Path, branch: str, remote: str) -> dict[str, str]:
    """``tracking ref -> sha`` of the branches of ``remote`` that are at their live tip."""
    live = read_live_remote(repo, remote)
    prefix = f"{_REMOTES}{remote}/"
    listing = _git(repo, "for-each-ref", "--format=%(refname) %(objectname)", prefix)
    if live is None or listing is None:
        logger.info("upstream_held: %s could not be read, so its commits stay listed", remote)
        return {}
    found: dict[str, str] = {}
    for line in listing.splitlines():
        ref, _, sha = line.partition(" ")
        name = ref.removeprefix(prefix)
        if name != branch and live.heads.get(name) == sha:
            found[ref] = sha
    default = f"{prefix}{live.default}"
    # The remote's default first, so it is the one named when several hold a commit.
    return dict(sorted(found.items(), key=lambda item: item[0] != default))


def upstream_holds(
    repo: Path, branch: str, tip: str, bases: Sequence[str], remotes: Iterable[str]
) -> tuple[UpstreamHold, ...]:
    """The live refs of ``remotes`` that hold commits of ``tip`` none of ``bases`` holds.

    Together they hold every commit left out; each is named with the commits it adds.
    """
    live: dict[str, str] = {}
    for remote in remotes:
        live.update(_live_refs(repo, branch, remote))
    if not live:
        return ()

    def beyond(shas: Iterable[str]) -> list[str] | None:
        listed = _git(repo, "rev-list", tip, "--not", *bases, *shas)
        return None if listed is None else listed.split()

    own, everything = beyond(live.values()), beyond(())
    if own is None or everything is None:
        return ()
    holds: list[UpstreamHold] = []
    left = everything
    while len(left) > len(own) and len(holds) < MAX_HOLDERS:
        mine = set(own)
        wanted = next(sha for sha in left if sha not in mine)
        holders = (
            _git(repo, "for-each-ref", "--format=%(refname)", "--contains", wanted, _REMOTES) or ""
        ).split()
        ref = next((each for each in live if each in holders), None)
        after = None if ref is None else beyond([*(hold.sha for hold in holds), live[ref]])
        if ref is None or after is None:
            break
        holds.append(UpstreamHold(ref, live[ref], len(left) - len(after)))
        left = after
    return tuple(holds)


def lost_hold(repo: Path, holds: Iterable[UpstreamHold]) -> str | None:
    """Why one of ``holds`` does not count any more, or None when all still do.

    The remote is read live, as at the request: a tracking ref alone may be all that is left of
    a branch the remote deleted since. What cannot be read holds nothing.
    """
    remotes = (_git(repo, "remote") or "").splitlines()
    for hold in holds:
        lost = _lost(repo, hold, remotes)
        if lost is not None:
            return (
                f"{lost}, and {hold.commits} commits were left out of the vote because "
                f"{hold.ref} holds them at {hold.sha[:12]}"
            )
    return None


def _lost(repo: Path, hold: UpstreamHold, remotes: Sequence[str]) -> str | None:
    """Why ``hold`` does not count any more, or None."""
    owners = [name for name in remotes if hold.ref.startswith(f"{_REMOTES}{name}/")]
    if not owners:
        return f"the remote of {hold.ref} is not configured any more"
    remote = max(owners, key=len)
    if _git(repo, "merge-base", "--is-ancestor", hold.sha, hold.ref) is None:
        return f"{hold.ref} no longer holds {hold.sha[:12]}: request the vote again"
    live = read_live_remote(repo, remote)
    if live is None:
        return f"the remote {remote} could not be read, so what it holds now is not known"
    tip = live.heads.get(hold.ref.removeprefix(f"{_REMOTES}{remote}/"))
    if tip is None:
        return f"the remote {remote} no longer has the branch of {hold.ref}: request the vote again"
    if tip not in (hold.sha, (_git(repo, "rev-parse", "--verify", hold.ref) or "").strip()):
        return f"{hold.ref} is behind the remote: run `git fetch {remote}` and try again"
    return None
