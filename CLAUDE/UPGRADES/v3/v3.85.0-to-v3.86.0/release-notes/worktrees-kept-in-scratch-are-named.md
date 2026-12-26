# Callout: The session start names linked worktrees kept in scratch

**Plan**: 00672

**Audience**: client projects

**A linked worktree in scratch that is past its time limit now has a line of its own at the session start.** The cleanup never deletes a worktree, and only clones were named before.

The line says how one of your own that is no longer needed goes: run `git worktree remove <path>`. Its branch stays, and the guard refuses when something would be lost.
