# Callout: The sweep keeps a remote branch that an open pull request still needs

**Plan**: 00672

**Audience**: everyone

**`branch-sweep --clean --remote` no longer deletes the head branch of an open pull request when only a release line holds its commits (issue #966).** Such a branch counts as merged, because the release line has it. But the pull request to the default branch is still open, and GitHub shows a request whose branch is deleted as closed, not merged. That record cannot be repaired.

The sweep now keeps the remote branch and names the pull request. The dry run and the hint after a local delete do not offer it either. `delete-branch --remote-only <name>` refuses it for the same reason. Once the release reaches the default branch, the same command deletes the branch. A branch that the default branch itself holds goes as before, and so does the local copy.

A branch kept this way still counts in the merged pool. The line gives the `branch-keep` command that frees its place.

The open pull requests are read with `gh`, and only when a release line is all that holds a branch. If GitHub cannot be read, the branch stays, with the reason. A remote that is no web address is not asked.
