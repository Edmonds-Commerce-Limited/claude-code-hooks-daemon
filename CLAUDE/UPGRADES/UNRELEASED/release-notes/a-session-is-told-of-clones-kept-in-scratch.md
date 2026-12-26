# Callout: A session is told of clones kept in scratch

**Plan**: 00672

**Audience**: everyone

**The session start names the scratch entries that are past their time limit but were kept because they hold a git repository (issue #1113).** It says how many it found, how old the oldest is and where they are, with the commands that show whether anything exists only there.

The cleanup itself is unchanged: it never deletes an entry with a git repository in it. Remove such a clone yourself once its work is pushed. A linked worktree is not listed: its commits are in the main repository.
