# Callout: a merged branch is handed over and removed automatically

**Plan**: 00656
**Audience**: everyone

A branch whose tip (local and remote) is an ancestor of another branch that exists on the remote is now handed over: any merge counts, with no list of integration lines. The daemon removes such branches itself, at most every ten minutes, from the every-prompt pool surface: the remote copy through the remote-delete proof and its lease on the proven tip, a linked worktree only when it loses nothing, and the local branch through the safe-delete engine. A local-only holder never counts, a holder being removed in the same run never vouches, and the default branch, protected and exempt names and integration lines are never removed. The next prompt carries one line naming what went. Unmerged work and dirty worktrees stay with a person.

While the open pool is over `branches.wip.cap` (block mode), any Agent/Task dispatch and a new plan (`mkplan.bash`, not `--journal`) are refused as well as branch creation and the stop. Every other tool call passes.

The stop gate no longer hands a branch over to a running agent: a work-queue record, a worktree lock or a `.claude/worktrees/` directory is a claim, and a claim never counts.

The pool warning is said once per session and pool, and again only when the pool's count or branches change, instead of on every tool call and prompt at the very strong level.
