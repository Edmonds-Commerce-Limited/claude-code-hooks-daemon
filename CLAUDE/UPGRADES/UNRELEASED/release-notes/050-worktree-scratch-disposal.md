# Callout: a worktree's leftover scratch no longer blocks its removal

**Plan**: none (GitHub #874, #596)
**Audience**: operators

A finished linked worktree often could not be removed: its own `untracked/scratch` held entries that nothing deleted. `scratch-sweep-apply` only swept the main checkout's scratch, and `scratch retire` only the caller's own session directory, so `git worktree remove` and `delete-branch` stayed refused.

- **The sweep covers linked worktrees.** `housekeeping --run scratch-sweep-apply`, run from the main checkout, now also sweeps each linked worktree's `untracked/scratch` under the same TTL, keep-marker, in-use and own-session rules. Disposal events are written to the main checkout's `untracked/scratch-disposal-events.jsonl`. A worktree with no scratch directory is skipped, and a linked worktree never sweeps its siblings. The automatic branch-hygiene run still sweeps only its own root.
- **Dispose a finished worktree at once.** `hooks-daemon scratch retire --worktree <path> [--dry-run]` ignores the TTL and minimum age and deletes every entry of that worktree's scratch the sweep judges DISPOSABLE. Anything else is kept, with a line starting `kept` that names the reason. `--worktree` cannot be combined with entry names. It exits non-zero if anything was kept.
- **What goes.** A session directory left holding only its marker is removed. A nested repository goes only when every commit in it is already held by the project's history (a clone of the project, or a repository with no commits). A repository with commits of its own is kept, and the line says so. A branch whose commits are patch-equivalent to merged work no longer pins the worktree.
- **Credentials-looking entries are deleted unread.** An entry holding a credentials-looking name (`credentials*`, `.aws`, `.ssh`, `*.pem`, `*.key`, `.env*`, token files, or a protected-secret pattern) is removed whole without opening any file in it. The output names only the top-level entry, never a path or content inside it. An entry with a keep marker, a git repository, or a live process stays and is judged by the usual rules.
- **After disposal** the command lists what, if anything, still blocks `git worktree remove`, so a plain `git worktree remove` and `delete-branch` can follow.
