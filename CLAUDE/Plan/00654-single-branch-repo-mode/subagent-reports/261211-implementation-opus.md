# Plan 00654 implementation report (W6, issue #616)

**Seat**: claude-code-hooks-daemon.4 (worker), Opus 5.5
**Branch**: `plan/single-branch-repo-mode` (pushed; merges frozen until v3.80.0)
**Commits**: 684944551 (1.1), e9299948a (1.2), d3e9a72cf (2.1), c9e39e26f (2.2, 2.3),
a35902926 (3.1-3.3, 4.1), a6236bf3b (4.2 acceptance tests), and the review-fix commit
that adds this report.

## What `branches.mode: single-branch` now does

| Surface                     | Behaviour                                                                                                                                                           |
| --------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `human_approval_check`      | A plain push of the default branch to `branches.remote` is not an act; a true merge of a daemon-made sub-agent branch is not a merge act                            |
| `ancestry_preserving_merge` | Direct commits reach the default branch, as `allow_direct_commits: true`; squash routes, fast-forward landings and re-landings stay refused                         |
| `branch_creation_guard`     | A new work-branch name in this repository is denied (`R-BRANCH-SINGLE-BRANCH-MODE`); another repository, exempt/default names, resets and isolated dispatch pass    |
| `worktree_create`           | Pools skipped; refused while a sub-agent branch is past `ephemeral_ttl_hours` unlanded; unreadable default or record refuses                                        |
| Stop guards                 | The default branch is judged; a sub-agent branch is never told to push, and holds the stop once overdue; a named branch is told to land, not push; no pool pressure |
| `branch_sweep`, ladder      | Pool notices silent; SessionStart lists only branches that should not exist                                                                                         |
| `git_upstream_checker`      | Unset mode is `auto-pull`; the generated config no longer pins `mode: warn`                                                                                         |
| Guard-drift report          | Switching to single-branch is reported as an owner-only change                                                                                                      |

Feature-branch mode is unchanged: every new path checks `branches.single_branch`.

## The unplanned finding (Task 3.3)

Plan 00655's `ancestry_preserving_merge` merged into main while this plan was open and
refuses every push of non-merge commits to the default branch. Without Task 3.3 the
mode would have passed the approval check and been denied by the next guard. The mode
now implies `allow_direct_commits`, and nothing more, so every landing instruction
this plan writes says `git merge --no-ff`.

## Verification

- Unit: the touched areas (session_start, worktree_create, stop, subagent_stop, config,
  the branch/ancestry/human-approval pre_tool_use files, guard drift, pre-push):
  3885 passed. The one failure was the stale config-surface snapshot, since
  regenerated. The review-fix tests were re-run and pass. A whole-suite run is refused
  outside the full-QA lock, so full QA is for the merge batch after v3.80.0.
- Acceptance: two tests declared `harness_cannot_produce` (this repository runs
  feature-branch mode); the acceptance contract tests pass.
- Client mode: a `scripts/dummy-client-repo.sh` fixture built from a35902926, set to
  `branches.mode: single-branch`, probed through its installed daemon:
  `git switch -c feat-x` was denied under `R-BRANCH-SINGLE-BRANCH-MODE`, and
  `git push origin main` with an unpushed direct commit was allowed. The probe showed
  the fix text printed twice; fixed.

## Independent review

A `code-reviewer` sub-agent reviewed the branch (report:
`untracked/agent-reports/auto/261211-102408-code-reviewer-a9d6784d70b5dfa7b.md`). Its
verdict was REQUEST CHANGES, and all four important findings are fixed with tests:

1. The template pinned `git_upstream_checker` `mode: warn`, so the default was unreachable.
2. The push classifier ignored the remote (`git push upstream main` passed).
3. The single-branch creation deny ignored repository and exempt names.
4. Fast-forward wording disagreed with `ancestry_preserving_merge`.

Of its suggestions, the named-branch push advice and the worktree refusal's pointer were
fixed. Not changed: the per-branch recomputation of the overdue set in the stop guard (it
runs only in single-branch mode, inside the stop budget), the default read from the
hook's cwd rather than the command's directory, and the silent inventory error in
`single_branch_lines` (it matches the sweep's existing silence).

## Not done / for the coordinator

- Success criterion "an isolated sub-agent lands and its branch is deleted" is covered by
  unit tests of each step, not by a live end-to-end sub-agent run in a single-branch
  repository.
- The config-changes manifest is drafted as `v3.81.0.yaml`; rename it if the next
  release takes another number.
- PLAN.md stays In Progress until the branch merges (the holding-area callout is
  `CLAUDE/UPGRADES/UNRELEASED/release-notes/004-single-branch-repository-mode.md`).
