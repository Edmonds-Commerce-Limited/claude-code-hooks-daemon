# Callout: running out of time while wording a refusal never prints a traceback

**Plan**: none (GitHub #811, #943)
**Audience**: operators

When a branch delete was already refused and the time budget ran out while the daemon was only working out the words for where the branch's work is held, or which branch of the same run holds it, the CLI printed a raw Python traceback. Nothing was wrong: the refusal stands and only its extra wording is left out, so those two cases now log at debug level and print nothing. Separately, `hooks-daemon worktree-reap --only NAME` no longer reads or proves the other worktrees at all, so a slow proof on an unrelated branch can no longer hold it up. A name that matches nothing is still reported as before.
