# Task 2.6: the git pre-push hook

## Shape

- `AncestryPreservingMergeHandler.pre_push_commits(repo, lines)` reads git's stdin lines and calls the shared `direct_commits_in_range` with the same `LandingPolicy` (factored into `_policy()`). Deletes and non-default remote refs are skipped; the remote sha is the base only when this clone has the commit, else the whole first-parent line is judged (fail closed, as the PreToolUse reading does).
- `src/claude_code_hooks_daemon/pre_push_guard.py`: hook text, `install_pre_push_hook`, `run_pre_push_guard`, and the `pre-push-guard` CLI verb.
- Install points: the controller's deferred start-up ("pre-push hook install") and `hooks-daemon repair` after a successful venv repair.

## Fail-open contract

Only exit `PRE_PUSH_REFUSED_EXIT` (86) from the guard blocks a push. A Python crash (1), argparse error or unreadable config (2), a missing launcher, or a hook with no work tree all print a WARNING on stderr and allow the push. The guard's own refusal is the only signal treated as a verdict.

## Chaining

An existing non-daemon `pre-push` is renamed `pre-push.local` and run first with the same args and stdin; its non-zero exit aborts the push. When `pre-push.local` already exists the install answers `manual` and changes nothing. A `core.hooksPath` outside the common git dir is never written (`manual`).

## Not done

- No doctor/status surface reports a `manual` answer to the user yet; the controller only logs it.
