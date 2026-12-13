# Callout: the automatic worktree prune spares a detached HEAD that no ref holds

**Plan**: 00665
**Audience**: operators

The hygiene run's prune of worktree registrations whose folder is gone now reads each registration's HEAD first. A registration whose detached HEAD commit is contained by no ref, or whose HEAD cannot be read or checked in time, is left in place and named in the log. A registration on a branch, or one whose commit a ref holds, is pruned as before.
