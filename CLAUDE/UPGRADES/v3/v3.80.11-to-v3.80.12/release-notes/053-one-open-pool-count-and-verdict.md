# Callout: the guard, branch-preflight and the banner now share one open-pool count and threshold

**Plan**: none (GitHub #763)
**Audience**: operators

Reported as issue #763.

- **Threshold.** Starting new work (a sub-agent dispatch or `mkplan.bash`) is now refused by the open pool at `branches.wip.cap` plus `branches.wip.creation_grace` (block mode), the same count and threshold that refuse a branch creation. Before, a dispatch or a new plan was refused one past the cap whatever the grace, while `branch-preflight` said a branch may be created.
- **Scope.** Only the open pool refuses new work. The parked pool, the merged pool, dormancy and an unreadable ledger still refuse a branch creation only, and `wip.mode: warn` still refuses no new work. An open pool that cannot be counted still refuses nothing.
- **Preflight line.** Preflight now prints `Open pool: N of cap C (the open pool refuses at R)` (the clause only in block mode), the count its verdict used. It prints the held-open (active-wip) list only when it holds entries, labelled as that list instead of as `active wip: 0 (of cap C)`.
- **Remote-tracking refs.** They count toward the pool in all three, a stale one included (its branch gone from the remote) until `git fetch --prune origin` removes it. The refusal says so when a listed branch has no local ref.
