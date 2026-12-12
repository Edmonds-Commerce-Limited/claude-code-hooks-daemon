# Review: #629 merge-commit enforcement branch (agent-ac87f7563b669d3d7-faf8ef18)

Reviewer: code-reviewer (Opus), 2026-12-10. Scope: `git diff origin/main...HEAD` (30 files, +2823/-316).

Reproduction script (kept as the evidence): `untracked/scratch/s-20261210T163909Z-7ab9aaec/review-629/probe.py`. It builds real throwaway clones (a bare origin, a topic branch pushed) and calls `AncestryPreservingMergeHandler.handle()` with a real `cwd`. Run it with the worktree venv python. Every finding below marked "probe" is a `BUG` line in its output. The script fails ruff (scratch style). Fix that before copying it into the plan folder.

## Verdict

REQUEST CHANGES. The squash-route text guards, the merge spellings, `git -C` / `cd` / `env` / `command` / `bash -c` spellings, explicit push refspecs (`topic:main`, `HEAD:main`, `+HEAD:refs/heads/main`, `--force-with-lease`, `<sha>:main`), the merge-commit landing, sync pulls and mentions in echo/grep/commit messages/heredocs all behave correctly, and the tests use real git repos where state matters. Three problems block merge:

- Every state-based guard reads git state from BEFORE the command runs, so the commonest compound landing gets through.
- Several everyday fast-forward spellings are missed.
- The guard blocks the sync command it recommends (`git pull --ff-only`) for anyone with `pull.rebase=true`.

## Critical

### C1. State is read before the command runs: `git checkout main && git merge --ff-only topic && git push origin main` is allowed (confidence 95)

Locations: `src/claude_code_hooks_daemon/utils/default_branch_landing.py:167`, `:266`, `:326` (`current_branch(repo)` at hook time); `:270-274` (the push range is computed from the local tip as it is now).

The checked-out branch is read once, before the command runs. Run from a topic branch, `git checkout main && git merge --ff-only topic` sees `topic` as current, so the ff reading skips it. The push in the same command then computes `main --not origin/main` from the not-yet-moved `main` and finds nothing. The same hole covers `git switch main && git cherry-pick X && git push` and `git checkout main && git pull --rebase && git push`. A careless agent writes exactly this one-liner; it is the classic "land it" recipe. Probe: `checkout main then ff-only (from topic)`.

Fix: when the same command contains a branch switch (`checkout`/`switch` without `-b`/`-c`, `checkout -B`), a `merge`/`pull`/`cherry-pick`/`rebase`/`reset`/`am`/`commit` BEFORE a `push`, deny. Alternatively, treat the branch named by the last preceding `checkout`/`switch` as current for the later runs. For the push, when an earlier run in the same command can move the pushed ref, judge the push conservatively: refuse unless that run is a `merge --no-ff`, or say "push in a separate call". Add tests for all three compounds.

## Important

### I1. Fast-forward landings missed: plain `git pull <remote> <topic>` and `FETCH_HEAD` (confidence 95)

Locations: `default_branch_landing.py:146` (a pull is judged only when `--ff`/`--ff-only` is explicit) and `:66` (`FETCH_HEAD` is in `_UPSTREAM_NAMES`, so it always counts as a sync).

On `main`:

- `git pull origin topic` fast-forwards main onto topic: ALLOWED (probe).
- `git pull --no-rebase origin topic`: ALLOWED (probe).
- `git fetch origin topic && git merge FETCH_HEAD` and `git merge --ff-only FETCH_HEAD`: ALLOWED (probe).

The push guard is the backstop, but C1 shows it can be passed in the same command, and a later `gh pr` route makes the local ff permanent.

Fix:

- Judge a pull with a source refspec whenever `--no-ff` is absent (or `merge.ff=false`/`pull.ff=false` is set): resolve the source as `<remote>/<branch>` and use `_would_fast_forward`.
- Remove `FETCH_HEAD` from `_UPSTREAM_NAMES`. A bare `git merge FETCH_HEAD` after a plain `git fetch` is the only sync form; detect that case (the preceding fetch names no refspec, or names the default branch) instead of whitelisting the name.

### I2. `git pull --ff-only` (the guard's own recommended sync) is denied when `pull.rebase` is set (confidence 95)

Location: `default_branch_landing.py:291-309`. `_pull_rebases` returns true from the `pull.rebase` config without regard to `--ff-only`. git 2.47 honours `--ff-only` over `pull.rebase=true`: it refused to rebase on a diverged clone ("Not possible to fast-forward, aborting"). Verified in a throwaway repo.

`pull.rebase=true` is a common global setting. With it, the deny message's own advice ("sync the default branch with git pull --ff-only") is itself denied, and so is a plain `git pull` on a clean main. Probes: `pull --ff-only with pull.rebase=true` and `pull with pull.rebase=true, nothing local`. The reference-clone pulls that issue #629 says to keep hit the same path: `git -C reference_repos/x pull --ff-only`, when the clone's checked-out branch is its default.

Fix: in `_pull_rebases`, return False when `--ff-only` is present. For a config-driven rebase, only deny when local main has commits that `@{u}` lacks: `rev-list @{u}..HEAD` is non-empty. A rebase of nothing re-applies nothing. Add both probes as tests.

### I3. `git rebase <upstream> <branch>` / `--onto` run while main is checked out is denied (confidence 85)

Location: `default_branch_landing.py:312-315, 318-330`.

`git rebase main topic` and `git rebase --onto main old topic` switch to `topic` first and rewrite only the topic. They are ordinary topic-branch rebases, which the deny message says "stay allowed", but issued from a main checkout they are denied (probes). `git checkout topic && git rebase main` from main is also denied; that is the mirror image of C1.

Fix: when a rebase has a second positional (the branch argument), judge that branch instead of the current one. Apply the same "last switch in the command" reading as C1.

### I4. Push guard misses: `--repo=`, URL remotes, config-driven destinations, glob refspecs (confidence 85)

Location: `default_branch_landing.py:178-203` and `:206-214`.

- `git push --repo=origin topic:main`: `_positionals` reads `topic:main` as the REMOTE, so there are no refspecs and nothing is judged. ALLOWED (probe). `_PUSH_VALUED` lists `--repo`, but the `=` spelling skips it and the remote really comes from the option.
- `git push <url> topic:main`: no tracking ref exists for a URL, so the range falls back to `--not --remotes`. A topic that has already been pushed (always true before landing) contributes nothing. ALLOWED (probe). The same applies to any remote name without fetched refs.
- `git push` with `push.default=upstream` on a branch that tracks `origin/main` (what `git checkout -b x origin/main` sets up), and `git push origin` with a `remote.origin.push` refspec: both ALLOWED (probes).
- `git push origin 'refs/heads/*:refs/heads/*'`: ALLOWED (probe).

Fix:

- Parse `--repo=<r>` as the remote.
- For a URL or a tracking-less remote, compute the base as `git ls-remote <remote> refs/heads/<default>` or fail CLOSED. Do not use `--remotes`: a pushed topic is always in `--remotes`.
- With no refspec, resolve the destination with git: `git push --dry-run --porcelain` names every ref a push would update, with no network write. That covers push.default, `remote.*.push` and globs in one place, and it replaces the hand parser.

### I5. GitHub merge and ref routes not covered: `gh pr merge -s`/`-r`, `gh api .../pulls/N/merge`, `gh api .../git/refs/heads/main` (confidence 90)

Location: `src/claude_code_hooks_daemon/handlers/pre_tool_use/ancestry_preserving_merge.py:82-89`; `src/claude_code_hooks_daemon/utils/forge_settings.py:173-208`.

- `gh pr merge -s 12` and `gh pr merge -r 12` are the short flags for `--squash`/`--rebase`. Both ALLOWED (probes). This predates the branch, but the branch claims "every squash route".
- `gh api -X PUT repos/o/r/pulls/12/merge -f merge_method=squash` (or `rebase`): ALLOWED (probe).
- `gh api -X PATCH repos/o/r/git/refs/heads/main -f sha=<sha> -F force=true` moves main to any commit, and is a force push. ALLOWED (probe).
- The forge-setting reading has three gaps:
  - GraphQL spellings (`squashMergeAllowed:true`, `rebaseMergeAllowed`, `requiresLinearHistory`, `allowsForcePushes`) are ALLOWED (probe).
  - A `-X GET` anywhere in the command disables the whole check, because `_GET_METHOD` searches the full command, not the segment: `gh api repos/o/r -X GET && gh api -X PATCH repos/o/r -F allow_squash_merge=true` is ALLOWED (probe).
  - `--input file.json` cannot be seen. That is acceptable, but say so in the claude_md "Not covered" list.

Fix:

- Add `-s`/`-r` to the gh patterns.
- Deny `gh api` writes to `pulls/<n>/merge` whose `merge_method` is not `merge`, and any non-GET to `git/refs/heads/<default>`.
- Add the GraphQL field names to `_SETTING_ON`.
- Scope `_GET_METHOD` to the segment holding the matched `gh api`.

### I6. Re-landing under new shas on a non-default branch is not accounted for (acceptance gap; confidence 80)

Issue #629, comment 2: "no agent route re-lands a topic's commits under new shas without accounting for the original branch". The branch deliberately allows cherry-pick and rebase off the default branch (`_REAPPLY_VERBOSE`, claude_md text). So `git switch -c topic-v2 origin/main && git cherry-pick origin/main..topic && git push -u origin topic-v2` followed by `gh pr merge --merge` lands topic's work while `topic` never reads as merged. The same is true of `git reset --soft origin/main` then `git commit` in two separate Bash calls on a topic branch: `squash_routes.py:163-181` only joins them within one command.

The plan does not record that this part of the acceptance is deferred (Plan 00655 PLAN.md has no task for it).

Fix: either add the guard the owner offered as the minimum, or record an explicit deferral with the owner's sign-off. The minimum guard: a cherry-pick of a range from another branch, or a rebase pushed under a new branch name, requires the source branch to be deleted with a recorded link (issue #628's branch-removal proof). Do not leave it silently out.

### I7. No config-changes manifest for the new option, new handler and removed hatch (confidence 85)

`CLAUDE/UPGRADES/UNRELEASED/config-changes/` holds only README.md. Its README asks for a manifest when a release adds an option or a handler: this branch adds `ancestry_preserving_merge.options.allow_direct_commits` and `handlers.session_start.forge_settings_advisor`, and removes the `MUST_SQUASH_BECAUSE` behaviour. Without the manifest, `check-config-migrations` cannot tell client installs about either.

Fix: add `v{next}.yaml` with `date: "UNRELEASED"` listing both keys. Mark `forge_settings_advisor` `recommended: true` so existing client configs that enumerate handlers do not ship it dormant.

Related: `release-notes/` now has two `001-` files (`001-landings-are-merge-commits.md` from #633 and `001-merge-commit-landings-enforced.md`). Renumber this one `002-`. Its header says `**Plan**: none (issue #629)`, but the work belongs to Plan 00655: cite it.

## Suggestions

- `ancestry_preserving_merge.py:132` and `squash_routes.py:110-114`: `git rebase --exec 'make test' main` on a topic branch is denied as a "squash route" (probe). `--exec` adds test steps and folds nothing. Since plain rebase on a topic is allowed, blocking `--exec` is inconsistent. Drop `-x`/`--exec` from `_rewrites_todo` or justify it in the deny text.
- `default_branch_landing.py:239-247`: a commit with no paths (`--allow-empty`) passes `all(...)` on an empty tuple and counts as "plan-only". This is harmless today; make it explicit (`paths and all(...)`) so a future reader does not mistake it for intent.
- `forge_settings.py:120-125, 139`: `GET branches/<default>/protection` needs admin rights. When a non-admin token gets 404 back, `protection` reads as None and the advisor tells the user "no branch protection, force pushes not prevented" on a protected repo (confidence ~60; worth one real-token check before release).
- `ancestry_preserving_merge.py:499-643`: the acceptance tests cover each rule's deny, but the allows are only two `echo` commands. Add state-backed allow tests for the sync (`git pull --ff-only` on the throwaway repo) and the `--no-ff` landing push. Those are where a false positive would stop real work.

## Positive observations

- State-dependent tests (`tests/unit/utils/test_default_branch_landing.py`, `TestPushGuard` etc.) build real clones with a bare origin, not mocks; the plan-dir, CLAUDE.md-regeneration and root-commit exemptions are each tested both ways.
- Executable-text scoping (`executable_git_runs`, `strip_inert_spans`) correctly ignores echo, grep, commit-message and quoted-heredoc mentions (probes all OK).
- Fail-open paths are explicit and logged (`forge_settings.read_forge_settings` via `log_and_continue`, `_new_commits` returning [] on git error). No QA suppressions or error-hiding patterns in the diff.
- `allow_direct_commits` is wired into guard-config drift as a human-only option and tested; it only gates the push reading (`_state_finding:370`), as the owner ruled.
