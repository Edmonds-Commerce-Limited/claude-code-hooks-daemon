# Callout: a parked or merged pool exactly at its cap warns on branch creation, only a pool over it refuses

**Plan**: 00474
**Audience**: operators

- **What was wrong.** `creation_report` refused creating any branch while the parked pool or the merged pool held `cap` members, so a pool sitting exactly at its cap froze all new work, although a cap is the number allowed. Open work already behaved correctly (it warns at the cap and denies past `cap + wip.creation_grace`).
- **What changed.** With `branches.parked.mode` or `branches.merged.mode` at `block`, a pool AT its cap now allows the creation with a warning that names the pool and how to clear a member. A pool OVER its cap still denies (`R-BRANCH-PARKED-POOL`, `R-BRANCH-MERGED-POOL`). The deny and `branch-preflight` read the one report, so they agree.
- **Unchanged.** A stale parked branch (past `branches.parked.max_age_days`) and an unkept or lapsed merged branch still deny whatever the count. Note an unkept merged branch is stale from day 0, so a merged pool holding one still denies until it is swept or kept.
- **Not changed.** `branch-park` still performs no cap check, so parking can push the pool over its cap; the next creation then denies until a member is cleared.
