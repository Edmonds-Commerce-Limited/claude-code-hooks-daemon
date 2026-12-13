"""Wording shared by every branch-limit deny (Plan 00558 DESIGN section 12).

One constant so the WIP-cap, dormancy, Stop-guard, force-removal and
evacuation denials, and their handler guidance, cannot drift apart.
"""

from typing import Final

BRANCH_LIMIT_PRINCIPLE: Final[str] = (
    "The limit exists so work FINISHES, never so it disappears. "
    "Finish a branch (merge it), or delete it only when the guard proves by "
    "machine that nothing is lost, or when an independent reviewer's verdict "
    "(`hooks-daemon branch-reject request <name>`) finds it holds no value; your "
    "own assertion that a branch is not needed never counts. Parking is a short, bounded "
    "pause, not a place to leave work. Work that serves another lane goes on "
    "that lane's branch, not a new one. A patch or copy saved under an ignored "
    "or untracked directory is lost work, not compliance. If the limit seems to "
    "force a choice between losing work and exceeding it, send the branch for the "
    "reviewer's verdict (`hooks-daemon branch-reject request <name>`); no person is asked."
)

#: The one condition every per-pool text puts on a delete, matching the principle above.
#: ``delete-branch`` has no confirmation flag; the other route is the reviewer's verdict.
POOL_DELETE_CONDITION: Final[str] = (
    "only when the guard proves nothing is lost, or an independent reviewer's verdict "
    "(`branch-reject request <name>`) finds it holds no value; your own assertion never counts"
)

#: What every per-pool text says about parking, matching the principle above.
POOL_PARK_CLAUSE: Final[str] = (
    "park it only as a short, bounded pause, with a reason "
    "(parking publishes nothing: a branch never pushed stays local)"
)

#: Branch-name globs that read as a recovery copy. Pools count only branches, so a
#: recovery copy kept as a branch is counted as open work; it belongs under
#: ``refs/archive/<name>``. Not configurable: a named constant.
RECOVERY_COPY_PATTERNS: Final[tuple[str, ...]] = (
    "rescue/*",
    "recovery/*",
    "backup/*",
    "*-rescue",
    "*-backup",
)
