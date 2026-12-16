# Callout: a merged worktree holding only regenerable leftovers is now reaped

**Plan**: none (hotfix, GitHub #760, #596)
**Audience**: operators

A merged worktree whose only leftovers are caches, build output, a venv, Composer-installed proxies or expired scratch is now reaped, with its branch. Before, `worktree-reap` and the branch sweep kept it over `__pycache__/` or `*.egg-info/` below the top level, `.mypy_cache/`, an `untracked/` venv, the `bin/` proxies Composer installs beside a committed script, and a scratch session directory holding only its own manifest.

Anything else untracked or ignored (an `.env`, a note beside the manifest, scratch inside its time-to-live, a nested git repository inside a cache or a file in the Composer bin directory that `composer.lock` does not name) still keeps the worktree, and the KEEP line names the path. A `.claude/hooks-daemon/` that is a git clone is refused as a nested repository and so is kept (GitHub #760, #596).
