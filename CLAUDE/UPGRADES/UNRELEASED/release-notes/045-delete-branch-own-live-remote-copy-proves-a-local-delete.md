# Callout: `delete-branch` now accepts a branch's own live remote copy at exactly its tip

**Plan**: none (GitHub #817)
**Audience**: operators

**This widens what proves a local delete.** `hooks-daemon delete-branch <name>` used to refuse a pushed, unmerged local branch even when its remote copy was identical to it, because a branch's own remote copy was never counted as a holder. It now deletes the LOCAL branch when `<remote>/<name>` is at EXACTLY the local tip in the live `git ls-remote` listing the command makes. The proof is the live listing, never a remote-tracking ref, so a stale tracking ref neither proves nor hides it. The deletion line names the proof as the branch's "own remote copy" (`<remote>/<name>`), the verdict tier is `remote-held`, and the usual `git branch <name> <sha>` restore line is printed.

**What still does not prove it** (each stays refused, fail closed):

- the own copy is ahead of the local tip (the refusal says so), or diverged from it;
- the live sha is not present in this clone;
- the copy was deleted from the remote, or the listing failed or timed out (no listing is no proof);
- the branch is checked out in a worktree, or is an integration line;
- an agent-created branch (an `agent-*` name or a creator record) is never proven by its own copy, from any route: `delete-branch` refuses and names `branch-reject request`, which accepts it for review, and the sub-agent-stop filing files it, since a local-only delete would orphan its remote copy.

**The remote copy keeps its own guards.** Only the local delete is widened. Deleting `<remote>/<name>` (`delete-branch --remote-only`, `branch-sweep --clean --remote`, the daemon's own cleanup) still needs the default, a declared integration line, a `release/*` holder or a vote, exactly as before. A branch's own copy is never a holder, so it cannot prove its own remote deletion, and deleting the local branch does not make the remote copy deletable. The automatic cleanup routes do not use the own-copy proof at all.

An own copy that is merely ahead is still named in the refusal, and its files are listed as "also on its own remote copy" instead of "content found only here". `branch-reject request <name>` now reports such an exact-tip non-agent branch as already proven.
