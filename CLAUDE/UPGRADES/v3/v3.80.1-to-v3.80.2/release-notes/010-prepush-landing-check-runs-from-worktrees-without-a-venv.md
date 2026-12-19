# Callout: the pre-push landing check now runs from a linked worktree that has no venv of its own

**Plan**: none (hotfix, GitHub #784)
**Audience**: operators

The `pre-push` hook's merge-commit landing check was skipped, with a warning, for a linked worktree whose venv is not at a resolver-named `untracked/venv-*` path: the worktree's launcher exits 5 and the push went ahead unchecked. The hook now falls back to the main checkout's launcher when the worktree's launcher exits 5, and that daemon judges the pushing worktree's refs (`--project-root` stays the worktree).

The skip warning remains for a daemon that is absent or broken in both places. A launcher that fails any other way (a crash, a config it cannot read) still fails open at once, without trying the main checkout.

An installed hook whose text is out of date is rewritten by `hooks-daemon repair` (or the next install), so existing clones pick this up.
