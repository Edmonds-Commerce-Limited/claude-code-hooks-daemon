# Callout: a worktree push judged by the main checkout no longer prints a no-venv error

**Plan**: none (GitHub #917)
**Audience**: operators

- **A checked push no longer reads as a failed check.** In a linked worktree with no venv of its own, the pre-push landing hook's first launcher exits 5 ("could not resolve a usable venv") and the main checkout's launcher then judges the push. The first launcher's error and repair advice are now held back, so the push shows only what the judging daemon said.
- **When nothing judges the push, the error still shows.** If no launcher can judge it (no venv in either checkout, or a launcher that crashes), the held error is printed before the usual `WARNING: ... the merge-commit landing check was skipped` line, as before.
- **The hook refreshes itself.** The installed `pre-push` hook carries the daemon version and is rewritten by the next daemon start or install at this version; nothing to do by hand. If the hook cannot make a temp file, it streams stderr as it always did.
