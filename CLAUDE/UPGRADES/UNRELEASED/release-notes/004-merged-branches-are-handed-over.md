# Callout: a merged branch is handed over and removed automatically

**Plan**: 00656
**Audience**: everyone

A branch whose tip (local and remote) is an ancestor of another branch that exists on the remote is now handed over: any merge counts, with no list of integration lines. The daemon removes such branches itself, at most every ten minutes, from the every-prompt pool surface: the remote copy through the remote-delete proof and its lease on the proven tip, a linked worktree only when it loses nothing, and the local branch through the safe-delete engine. A local-only holder never counts, a holder being removed in the same run never vouches, and the default branch, protected and exempt names and integration lines are never removed. A holder may also be a remote ref under another namespace in `branches.holder_namespaces` (default `refs/archive/*` beside branches), which the run mirrors locally, so the open pool stops counting a branch kept only in an archive ref.

Safety:

- Before any local delete, the holder's tip is re-read from the live remote. A holder that was deleted, rewritten or cannot be reached keeps the branch.
- A branch that never carried a commit of its own (a fresh branch at its base) is never handed over.
- A linked worktree used in the last hour is kept, and the proof is re-run before a worktree is removed.

The next prompt carries one line naming what went and how many were kept for a person. Unmerged work and dirty worktrees stay with a person.

The remote-delete proof now also accepts a feature that is patch-equivalent on a surviving integration line other than the default. The live tips of both that line and the default are re-checked before the delete.

While the open pool is over `branches.wip.cap` (block mode), any Agent/Task dispatch and a new plan (`mkplan.bash`, not `--journal`) are refused as well as branch creation and the stop. Every other tool call passes. Under that cap nothing refuses: a dormant branch or a full or stale merged pool is named as a warning when a branch is created, not a refusal. The parked pool keeps its own cap, since a park is meant to be short.

The same automatic run also applies the expired-scratch housekeeping step (`scratch-sweep-apply`), each entry archived and restorable, and its count rides in the same one line.

The stop gate no longer hands a branch over to a running agent: a work-queue record, a worktree lock or a `.claude/worktrees/` directory is a claim, and a claim never counts.

The pool warning is said once per session and pool, and again only when the pool's count or branches change, instead of on every tool call and prompt at the very strong level.
