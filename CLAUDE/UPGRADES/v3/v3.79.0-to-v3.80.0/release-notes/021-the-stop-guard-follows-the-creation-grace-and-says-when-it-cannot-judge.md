# Callout: the stop guard follows `wip.creation_grace`, and an unjudged stop says why

**Plan**: 00665
**Audience**: everyone

The branch stop guard now holds a stop over the open pool only past `branches.wip.cap` plus `branches.wip.creation_grace`, the point where the creation guard refuses a new branch. Between the cap and that point the pool is reported without holding the stop. With `creation_grace: 0` the stop is held as soon as the pool is over the cap, as before. The creation guard's rule text now says the same: it denies at the cap plus the grace, so a grace of 0 denies at the cap itself.

The dormancy `warn` mode now reports a branch idle for the block age as an advisory on the stop. Before, no such report could be produced under `warn`.

When the guard cannot judge (the branch list or touch records are unreadable, a git call fails or the time budget runs out, or the guard itself fails), the stop is still allowed, and the stop's context now states the reason instead of staying silent.
