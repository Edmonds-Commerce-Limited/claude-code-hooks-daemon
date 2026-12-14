# Callout: branch, worktree, merge, stash and scratch refusals name no off switch

**Plan**: 00665
**Audience**: operators

A refusal from these guards no longer ends with a `To disable: ...` line: `ancestry_preserving_merge`,
`branch_creation_guard`, `branch_reject_dispatch_gate`, `branch_stop_guard`, `branch_subagent_stop_guard`,
`destructive_git`, `detached_head_commit_guard`, `git_stash`, `human_approval_check`, `merge_to_main_approval`,
`scratch_cap_guard`, `scratch_keep_marker_guard`, `scratch_unowned_entry`, `subagent_worktree_write_guard`,
`worktree_create` and `worktree_file_copy`. They protect work a session must not lose, so a refusal names the route
that finishes or retires the work, never a way to switch the guard off. Every other guard keeps the line.

Switching any of them off, or setting one of the `branches.*` modes listed in the active-wip callout (162), is the
project owner's own edit of `.claude/hooks-daemon.yaml`; no refusal offers it. Those modes govern the pools, the stop
guard, evacuation, duplicate names and cleanup after a merge. They do not let a typed local or remote branch delete, a
`git stash`, a commit on a detached HEAD, a branch reset that drops commits or a rewrite of a `refs/hooks-daemon/` ref
through. `branches.force_removal.mode: off` ungates only `git worktree remove --force`; a typed `git branch -D` stays
refused whatever it is set to, and `hooks-daemon delete-branch <name>` remains the route.
