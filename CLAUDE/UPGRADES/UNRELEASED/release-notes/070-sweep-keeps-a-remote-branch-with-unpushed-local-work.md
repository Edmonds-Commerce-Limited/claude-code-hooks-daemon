# Callout: `branch-sweep --clean --remote` keeps a remote branch a local branch is ahead of

**Plan**: none (GitHub #995)
**Audience**: operators

For agents that land work by seeding a remote branch at a line's tip: a land flow can seed a remote branch at a protected line's tip, commit the work meant for it locally, then push. Seeded at the tip, the remote branch counts as merged into that line, so `branch-sweep --clean --remote --apply` could delete it before the push and break the land.

The sweep now keeps a merged remote branch when a local branch holds commits it does not have. That local branch is either:

- the one with the same name;
- a branch of another name whose upstream is that remote branch.

The skip line names the local branch: push it or delete it, and the next sweep cleans the remote copy. A merged remote branch whose local copy is level with it or behind it is still deleted, as before.
