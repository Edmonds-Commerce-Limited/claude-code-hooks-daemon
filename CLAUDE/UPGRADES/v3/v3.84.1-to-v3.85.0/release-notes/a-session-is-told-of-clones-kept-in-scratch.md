# Callout: A session is told of clones kept in scratch

**Plan**: 00672

**Audience**: everyone

**The session start names the scratch entries that are past their time limit but were kept because they hold a git repository (issue #1113).** It says how many it found, how old the oldest is and where they are, with the command that removes one.

The cleanup itself is unchanged: it never deletes an entry with a git repository in it. `hooks-daemon scratch remove-clone <path>` deletes one clone, named by its path, and only when nothing would be lost: every commit, stash and reflog entry is held by a live remote or by the main checkout, no changed, untracked or ignored file, no hook of its own and no other repository is in it, and no process or live session uses it. Otherwise it deletes nothing and lists the reasons. `--dry-run` prints the same verdict.

A linked worktree is not listed: its commits are in the main repository.
