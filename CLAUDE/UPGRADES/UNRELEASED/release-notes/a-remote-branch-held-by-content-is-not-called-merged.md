# Callout: A remote branch held by content is not called merged

**Plan**: 00672
**Audience**: projects that delete remote branches with `delete-branch` or `branch-sweep`

**The report of a remote delete says what was proven, and prints the restore command when no branch keeps the commit** (issue #1156). A branch can go because the default holds all of its content in other commits: the same patches, or a merge rebuilt from parents it already has. The report called such a branch merged and held by the default, although the default does not contain its tip. It now says that every commit is patch-equivalent or rebuilt, and gives `git push <remote> <commit>:refs/heads/<name>`. The proof itself is the same as before, and no content was lost.
