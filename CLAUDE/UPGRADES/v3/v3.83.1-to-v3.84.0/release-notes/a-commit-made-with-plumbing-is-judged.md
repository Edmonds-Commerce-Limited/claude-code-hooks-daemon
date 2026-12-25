# Callout: a commit made with git plumbing is judged like `git commit`

**Plan**: 00672

**Audience**: everyone

**A command that records the index with `git write-tree` and `git commit-tree` now goes through the same commit checks as `git commit` (issue #1087).** These are the scan for blocked terms, the lint check, the conflict-marker check and the remote-docs check. Before, none of them saw such a commit. The message given to `git commit-tree` is scanned too, whether it stands behind `-m`, in a file or in a here-document. The commit is judged where it runs: a linked worktree by its own index, and another repository like any commit there.

**A refusal is gone as well.** After `cd other && t=$(date) && git commit`, the project's own staged files were judged too, as if the `cd` might have failed. Now only the repository of the commit counts.

When the command does not write the tree itself, the guards cannot tell what the commit holds. `sensitive_content` then allows the command with a note that the content was not checked. Use `git commit` to have it checked.
