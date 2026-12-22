# Callout: Removing a worktree of the daemon's own repository deletes its regenerable runtime files (GitHub #1006)

**Plan**: 00670
**Audience**: operators

In a linked worktree of the daemon's own repository, `worktree-reap` and `branch-sweep --clean` treat the daemon's runtime files as regenerable and delete them with the worktree: venvs, sockets no process holds, PID and lock files, the lint and test caches, the build and QA directories under `untracked/`, agent reports already saved in a merged line, and release artefacts that match what GitHub published. Such worktrees used to be kept with "untracked files" until someone cleared them by hand. Anything a person put in those named directories (`untracked/logs/`, `untracked/bin/`, `untracked/qa/`) is now deleted on removal, so keep notes elsewhere. No link is followed: only two named links (`untracked/lsp-venv` and the `.claude/hooks-daemon` shim) are removed, never their targets. Nested repositories, scratch and every client project are untouched.
