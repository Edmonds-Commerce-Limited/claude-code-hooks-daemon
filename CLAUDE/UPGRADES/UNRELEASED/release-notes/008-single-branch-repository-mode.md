# Callout: single-branch repository mode

**Plan**: 00654
**Audience**: operators

Issue #616. A repository whose owner works on the default branch alone can now say so with `branches.mode: single-branch`. Committing on the default branch and pushing it is then allowed with no cited approval, and `ancestry_preserving_merge` lets those direct commits through. Squash routes, fast-forward landings and re-landings are still refused. Every named branch creation is denied under the new `R-BRANCH-SINGLE-BRANCH-MODE`. Parallel sub-agents still work through `isolation: "worktree"`: the throwaway branch must land with `git merge --no-ff` within `branches.ephemeral_ttl_hours` (default 24). Until an overdue one lands, no new worktree is made and the stop is held.

In this mode the branch pools and their notices are off, the stop guard holds a stop over unpushed commits on the default branch, and `git_upstream_checker` defaults to `auto-pull`. The default, `feature-branch`, is unchanged. Switching modes is the owner's decision; the session-start guard-drift report names it. Details: `docs/guides/CONFIGURATION.md`, "Single-branch repositories"; example: `examples/single_branch/hooks-daemon.yaml`.
