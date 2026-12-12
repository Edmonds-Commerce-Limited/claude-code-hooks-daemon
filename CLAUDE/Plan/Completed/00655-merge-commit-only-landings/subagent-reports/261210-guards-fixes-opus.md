# #629 guard fixes: progress and handoff (Plan 00655)

Branch: `agent-ac87f7563b669d3d7-faf8ef18` (draft PR #634). Review being answered:
`261210-guards-review-opus.md` (this folder). Reviewer probe, repointed at a worktree's
`src/`: copy `/workspace/.claude/worktrees/agent-ac87f7563b669d3d7-faf8ef18/untracked/scratch/s-20261210T163909Z-7ab9aaec/review-629/probe.py`,
change its `sys.path` line, run it with the worktree venv python. Every `BUG` line is an open finding.

## Done

- Review report committed at this path's sibling (`261210-guards-review-opus.md`).
- **I6(a)**: `squash_routes.squash_route` returns `RESET` for any `git reset --soft|--mixed <rev>`
  (rev not HEAD/@) and for a mode-less reset to a revision-looking word, on any branch, with or
  without a following commit. `soft_reset_invocations` is gone; `ambiguous_reset_invocations`
  returns mode-less `git reset <word>` runs, and the handler's `_resets_to_a_revision` resolves the
  word (an existing path is an unstage; a commit other than HEAD's is a tip move). Bare
  `git reset`, `git reset HEAD`, `git reset [HEAD] -- paths` stay allowed.
- **Suggestion (--exec)**: `git rebase --exec/-x` no longer counts as a todo-rewriting rebase.
- **I6(b)**: PLAN.md Task 2.7 (patch-id re-land detection, links #628) added as ⬜.
- PLAN.md Task 2.6 (push-time hook) added as ⬜; Task 2.5 marked 🔄.
- Tests: `tests/unit/utils/test_squash_routes.py` + `tests/unit/handlers/pre_tool_use/test_ancestry_preserving_merge.py`: 190 passed. ruff, mypy clean.

## Left (in this order)

01. **C1 simulation** in `utils/default_branch_landing.py`: walk `executable_git_runs` in order,
    keep a per-repo (key: `rev-parse --show-toplevel`) simulated branch. `checkout/switch` with
    `-b/-B/-c/-C/--orphan X` -> X; `checkout X` where refs/heads/X or a DWIM remote X exists -> X;
    a commit -> detached; `checkout -` -> `@{-1}`; `--` / paths -> no change; `rebase <up> <branch>`
    ends on <branch>. A switch is CERTAIN for a later run only when every operator between them
    (`SimpleCommand.operator`, matched by `GitInvocation.position`) is `&&`; otherwise both the
    old and new branch are possible and the deny rules fire if ANY possible branch is the default.
    Push: when an earlier run in the same command may move the default ref (merge without
    --no-ff, non-sync pull, cherry-pick, rebase, reset, am, `checkout -B`, `branch -f/-M/-C`,
    update-ref) deny with "push in a separate call"; leave commit/revert to the push-time hook.
02. **I1**: judge `git pull <remote> <src>` without `--no-ff` (and without `pull.ff/merge.ff=false`):
    resolve `<remote>/<src>`, deny if it would fast-forward; unresolvable -> deny (fail closed).
    Drop FETCH_HEAD from `_UPSTREAM_NAMES`; a sync is a target whose commit is already reachable
    from `refs/remotes/<remote>/<default>`. For `merge FETCH_HEAD` after a same-command
    `git fetch <remote> <src>`, judge `<remote>/<src>`.
03. **I2**: `_pull_rebases` false with `--ff-only`; a source-less rebasing pull only counts when
    `<branch>@{u}..<branch>` is non-empty. A rebasing pull WITH a non-default source still denies.
04. **I3**: rebase with a second positional (skip `--onto/-s/-X/-x/--exec` values) judges that branch.
05. **I4**: parse `--repo=<r>`; a URL matching a configured remote's url uses that remote; no base
    ref -> walk the source's whole first-parent history and deny any non-exempt commit with a
    "fetch the remote's default branch first" reason (fail closed, no `--remotes`). No-refspec
    pushes: `remote.<r>.push` refspecs (single-`*` glob mapping), else `push.default`
    (current/upstream/tracking/simple/matching/nothing). Glob refspecs on the command line too.
    xargs-fed pushes are left to the pre-push hook.
06. **I5** (`handlers/pre_tool_use/ancestry_preserving_merge.py`, `utils/forge_settings.py`): gh pr merge
    short flags (`-s`, `-r`, also inside bool clusters of `[dmrs]`); `gh api` to
    `pulls/<n>/merge` with `merge_method=squash|rebase` (and GraphQL `mergeMethod:SQUASH|REBASE`);
    non-GET `gh api` to `git/refs/heads/<default>`; GraphQL names `squashMergeAllowed`,
    `rebaseMergeAllowed`, `requiresLinearHistory`, `allowsForcePushes` in `_SETTING_ON`; scope
    `_GET_METHOD` to the segment of each `gh api` (check whether `strip_inert_spans` blanks the
    quoted GraphQL body before choosing raw vs stripped segments); add `--input file` to the
    claude_md "Not covered" list.
07. **Pre-push hook (coordinator acceptance)**: shared function
    `direct_commits_in_range(repo, local_sha, remote_sha|None, policy)` used by both the PreToolUse
    push reading and a new CLI verb (pattern: `daemon/plans_cli.py` register function, built from
    config like `cli.py` ~3550 with `apply_handler_options`) that reads
    `<local ref> <local sha> <remote ref> <remote sha>` lines from stdin, skips deletes, judges a
    remote ref equal to `refs/heads/<default>`, honours `allow_direct_commits` and warn mode, exits 1
    with the commit list. Zero or unknown remote sha -> whole history (fail closed). Install like
    `plans_meta._install_hook` (own `<common git dir>/hooks` only; existing non-daemon hook renamed
    `pre-push.local` and run first with the same stdin; marker line; launchers from
    `utils.cli_command.launcher_spellings`), from the controller's deferred startup list
    (`daemon/controller.py` ~500). TDD with a real repo + bare remote + a real `git push`.
08. **Suggestions**: `forge_settings._fetch`: only a "Branch not protected" 404 means unprotected;
    403 / plain "Not Found" -> protection unknown -> no force-push finding.
    `_exempt`: `paths and all(...)`. State-backed ALLOW acceptance tests for `git pull --ff-only`
    sync and the `--no-ff` landing push.
09. **I7**: `CLAUDE/UPGRADES/UNRELEASED/config-changes/v{next}.yaml` (`date: "UNRELEASED"`) listing
    `handlers.pre_tool_use.ancestry_preserving_merge.options.allow_direct_commits` and
    `handlers.session_start.forge_settings_advisor` (`recommended: true`) — read that folder's
    README and an existing released manifest for the schema; rename
    `release-notes/001-merge-commit-landings-enforced.md` to the next free number and set
    `**Plan**: 00655`.
10. PLAN.md statuses; push with `git push origin HEAD:agent-ac87f7563b669d3d7-faf8ef18`.

## Notes

- The issue-assignment guard needed `bin/hooks-daemon issue-validity 629 --claim` before a commit;
  it is now claimed.
- Each `edit` batch is linted after every step; write the final form in one edit so the hook
  does not fill the context with intermediate failures.
