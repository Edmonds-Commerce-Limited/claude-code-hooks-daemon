# Callout: automatic branch hygiene prunes stale worktree registrations

**Plan**: 00665
**Audience**: everyone

A released detached worktree whose directory is gone stayed registered and `prunable` in the clone until someone pruned it by hand. The automatic branch-hygiene run now prunes such a registration itself, and its one report line names each pruned path.

Only a registration that this side can prove is its own is pruned: its directory is gone here and its origin marker names this side's main checkout. A registration made from the other side of a shared checkout (a container path seen from the host, or a host path seen from a container), and any registration with no proof either way, is spared and never pruned.
