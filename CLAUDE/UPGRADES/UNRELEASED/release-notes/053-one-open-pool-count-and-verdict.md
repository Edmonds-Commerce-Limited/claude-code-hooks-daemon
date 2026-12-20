# Callout: the guard, branch-preflight and the banner now share one open-pool count and verdict

**Plan**: none (GitHub #763)
**Audience**: operators

Starting new work (a sub-agent dispatch or `mkplan.bash`) is now refused at the same point as creating a branch: `branches.wip.cap` plus `branches.wip.creation_grace`, by the same pools, so `branch-preflight` and the guard give one answer for all three kinds of new work. Before, a dispatch or a new plan was refused one past the cap whatever the grace, while preflight said a branch may be created. Preflight now prints `Open pool: N of cap C (new work is refused at R)`, the count the verdict uses, and prints the held-open (active-wip) list only when it holds entries, labelled as that list instead of as `active wip: 0 (of cap C)`. Remote-tracking refs count toward the pool in all three, a stale one included (its branch gone from the remote) until `git fetch --prune origin` removes it, and the refusal now says so when a listed branch has no local ref (reported as issue #763).
