# Callout: an absent worktree seed entry is skipped, not refused

**Plan**: 00665
**Audience**: projects that configure `worktree_create` seed entries

One missing git-ignored file (an env file, say) used to refuse every isolated sub-agent worktree. A seed entry whose source is absent from the main checkout is now skipped: the worktree is still created and the WorktreeCreate output carries a one-line note naming each skipped entry. `bin/hooks-daemon check-worktree-seed` lists each configured entry whose source is missing.

Everything else still refuses creation: an entry that exists but cannot be placed or copied (a dangling or unreadable source), a copy the secret guard protects, an uncommitted protected seed, and an absolute, `..` or out-of-repository path. A seed file's content is never read, only its path and whether it exists.
