# Callout: a merged worktree whose scratch holds session directories is cleared without a human

**Plan**: 00646
**Audience**: client projects

- **What changed.** `branch-sweep --clean` and `worktree-reap --reap` used to keep any worktree whose `untracked/scratch/` held an `s-*` session directory and ask a human to file or delete its children by hand. They now archive the children into the main checkout's store like any other scratch entry and then remove the worktree.
- **Restorable.** Before archiving, the same-named session directory is made in the main checkout, so `scratch-sweep restore <id>` puts each child back there after the worktree is gone. The worktree's session manifest is carried over; a session with none gets one made from its directory name.
- **Same rules as before.** Each child is judged by the same verdicts and rechecks as a root entry, and the whole worktree is kept if any child is kept, protected, referenced, stuck or in use. A keep marker on the session directory still keeps it, as does a session-named link, file or repository.
- **Not changed.** A plain `scratch-sweep --apply` run inside a linked worktree still archives session children without making the main-checkout directory, so those cannot be restored once that worktree is removed.
