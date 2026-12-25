"""Wording shared by every branch-limit deny (Plan 00558 DESIGN section 12).

One constant so the WIP-cap, dormancy, Stop-guard, force-removal and
evacuation denials, and their handler guidance, cannot drift apart.
"""

import shlex
from typing import Final

#: Below this age a branch or worktree with no history of its own is as consistent with
#: "just created, about to be worked in" as with "finished seconds after being created",
#: so nothing removes it or treats it as finished work yet. The worktree reaper and the
#: liveness check for a branch the default has moved past share this one floor.
JUST_STARTED_FLOOR_SECONDS: Final[int] = 15 * 60

#: The argument ``branch-reject request`` requires (one line saying why the branch holds no
#: value). A refusal prints the vote line with this placeholder, which the agent fills in;
#: without it the printed line fails when copied.
REASONS_ARGUMENT: Final[str] = "--reasons '<why it holds no value>'"

#: What keeps a worktree from an automatic removal (``branch_cleanup.removal_regenerable``),
#: for the help of the verbs that remove one.
IGNORED_FILES_KEEP_A_WORKTREE: Final[str] = (
    "A worktree is kept for any ignored file in it, except an empty folder, a link into the "
    "main checkout, an unchanged seeded copy and files the daemon itself made; no setting "
    "widens this"
)

#: The vote line, with a branch-name placeholder, for prose that names the route.
VOTE_REQUEST_LINE: Final[str] = f"branch-reject request <name> {REASONS_ARGUMENT}"

#: The valid ways to bring a branch pool under its limit, in the order a refusal states
#: them. Every branch-limit refusal carries this one text (through the principle below);
#: none of the routes forces, resets or removes anything.
VALID_ROUTES: Final[str] = (
    "Valid routes, in order: "
    "(1) land it: finish and merge the branch; "
    "(2) merge finished, independently reviewed work into a declared release integration "
    "line (an open `release/*` branch listed in `branches.integration_lines`) and let CI "
    "run on the batch, after which the branch leaves the pool; "
    f"(3) the no-value vote, `hooks-daemon {VOTE_REQUEST_LINE}`, for a branch that "
    "holds no value; "
    "(4) park it with a reason, as a short bounded pause "
    "(`hooks-daemon branch-park <name> --reason ...`); "
    "(5) only the project owner may raise the limit (`branches.wip.cap`), and only on "
    "genuine need; an agent does not change it."
)

BRANCH_LIMIT_PRINCIPLE: Final[str] = (
    "The limit exists so work FINISHES, never so it disappears. "
    "A branch is deleted only when the guard proves by "
    "machine that nothing is lost, or when an independent reviewer's verdict "
    "finds it holds no value; your "
    "own assertion that a branch is not needed never counts. Parking is a short, bounded "
    "pause, not a place to leave work. Work that serves another lane goes on "
    "that lane's branch, not a new one. A patch or copy saved under an ignored "
    "or untracked directory is lost work, not compliance. If the limit seems to "
    "force a choice between losing work and exceeding it, take a valid route; "
    f"no person is asked for the vote. {VALID_ROUTES}"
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
