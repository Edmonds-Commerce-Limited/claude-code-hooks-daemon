# Callout: the branch pool ladder now names a pool that refuses creation because a branch is stale

**Plan**: none (GitHub #1010)
**Audience**: client projects

For agents in repositories with `branches.parked` or `branches.merged` in `block` mode: the creation guard refuses a new branch when the parked pool holds a park older than `branches.parked.max_age_days`, or when the merged pool holds a stale merged branch (neither deleted nor kept) while the open pool is over its cap. It refuses whatever the pool's count. The warning ladder on the stop hook, session start and every-call surfaces scored a pool only by its count against its cap, so a stale pool under its cap refused creation with no line from the ladder.

The ladder now reads the same stale members the creation report does. A `block` pool whose stale member refuses creation is at the block level, worded `HOLDS A STALE BRANCH (a new branch is refused)`, and the stale branch is the one it names to close first. Where creation does not refuse, nothing changes: a pool in `warn` mode, and a merged pool while the open pool is within its cap (a merged branch is stale from the day it merges until it is kept or deleted, so warning on it there would warn every repository that has one).
