# Callout: the automatic worktree prune spares a detached HEAD that no ref holds

**Plan**: 00665
**Audience**: operators

The hygiene run's prune of worktree registrations whose folder is gone now reads each registration's HEAD and HEAD reflog first. A registration with a commit that no ref holds, or whose files cannot be read or checked in time, is left in place and named in the log with the `git branch <name> <sha>` command that lets the next run prune it. A registration on a branch, or one whose commit a ref holds, is pruned as before.
