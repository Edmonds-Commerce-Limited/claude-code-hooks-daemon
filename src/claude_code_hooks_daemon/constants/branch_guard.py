"""Wording shared by every branch-limit deny (Plan 00558 DESIGN section 12).

One constant so the WIP-cap, dormancy, Stop-guard, force-removal and
evacuation denials, and their handler guidance, cannot drift apart.
"""

import shlex
from typing import Final

#: The argument ``branch-reject request`` requires (one line saying why the branch holds no
#: value). A refusal prints the vote line with this placeholder, which the agent fills in;
#: without it the printed line fails when copied.
REASONS_ARGUMENT: Final[str] = "--reasons '<why it holds no value>'"

#: The vote line, with a branch-name placeholder, for prose that names the route.
VOTE_REQUEST_LINE: Final[str] = f"branch-reject request <name> {REASONS_ARGUMENT}"

BRANCH_LIMIT_PRINCIPLE: Final[str] = (
    "The limit exists so work FINISHES, never so it disappears. "
    "Finish a branch (merge it), or delete it only when the guard proves by "
    "machine that nothing is lost, or when an independent reviewer's verdict "
    f"(`hooks-daemon {VOTE_REQUEST_LINE}`) finds it holds no value; your "
    "own assertion that a branch is not needed never counts. Parking is a short, bounded "
    "pause, not a place to leave work. Work that serves another lane goes on "
    "that lane's branch, not a new one. A patch or copy saved under an ignored "
    "or untracked directory is lost work, not compliance. If the limit seems to "
    "force a choice between losing work and exceeding it, send the branch for the "
    f"reviewer's verdict (`hooks-daemon {VOTE_REQUEST_LINE}`); no person is asked."
)

#: The one condition every per-pool text puts on a delete, matching the principle above.
#: ``delete-branch`` has no confirmation flag; the other route is the reviewer's verdict.
POOL_DELETE_CONDITION: Final[str] = (
    "only when the guard proves nothing is lost, or an independent reviewer's verdict "
    f"(`{VOTE_REQUEST_LINE}`) finds it holds no value; your own assertion never counts"
)

#: What every per-pool text says about parking, matching the principle above.
POOL_PARK_CLAUSE: Final[str] = (
    "park it only as a short, bounded pause, with a reason "
    "(parking publishes nothing: a branch never pushed stays local)"
)


#: What every text that lists ways to work says about a checkout with no branch.
POOL_DETACHED_CLAUSE: Final[str] = (
    "a detached checkout (`git worktree add --detach`, `git worktree add -d`, "
    "`git worktree add` with no branch, `git switch --detach`, `git checkout --detach`) "
    "is read-only only (tests, reviews); author on a branch"
)


def local_fix_routes(name: str, target: str | None, vote_command: str) -> str:
    """The fix for an unmerged branch no remote holds: local routes only, nothing published.

    Merge it into its target branch, or file the no-value vote. A push is never in this
    text: publishing an unpublished branch is not a fix a refusal may offer. The name is
    shell-quoted in the merge command; ``vote_command`` arrives built, so the caller quotes
    the name it passes there.
    """
    return (
        f"merge `{name}` into {target or 'its target branch'} "
        f"(`git merge --no-ff {shlex.quote(name)}` there), or file the no-value vote "
        f"(`{vote_command}`)"
    )


#: Branch-name globs that read as a recovery copy. No recovery copy is kept (merged
#: means done and safe), so such a branch is pointed at merging or the no-value
#: vote. Not configurable: a named constant.
RECOVERY_COPY_PATTERNS: Final[tuple[str, ...]] = (
    "rescue/*",
    "recovery/*",
    "backup/*",
    "*-rescue",
    "*-backup",
)
