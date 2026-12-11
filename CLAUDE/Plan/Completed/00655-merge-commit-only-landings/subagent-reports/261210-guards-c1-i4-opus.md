# #629 guard fixes C1, I1-I4: progress and handoff (Plan 00655)

Branch: `agent-ac87f7563b669d3d7-faf8ef18` (draft PR #634). Answers findings C1, I1, I2,
I3 and I4 of `261210-guards-review-opus.md` (this folder). The pre-push hook (Task 2.6)
is NOT started; its design is below.

## Done

| Finding | Commit    | What it became                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| ------- | --------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| C1      | 46c6031f4 | New `utils/branch_simulation.py`: `run_sites(command, cwd)` gives each git run the branches it may run on (checkout/switch incl. `-b/-B/-c/-C/--orphan/--detach/-`, remote-guess checkouts, `rebase <up> <branch>`), keyed per working-tree top level. Certain only through an unbroken `&&` chain, else both branches stay possible. All three readings use it. New `default_moved_before_push`: a push after an earlier run that may move the local default (ff merge, cherry-pick, rebase, reset, am, `branch -f`, `update-ref`, `checkout -B`) is denied, "push in a separate call". |
| I1      | 7c542d69f | A pull with a source refspec is judged whenever `--no-ff` is absent, as `<remote>/<src>`, `pull.ff` before `merge.ff`; an unfetched source fails closed. `FETCH_HEAD` left `_UPSTREAM_NAMES`: it is read as the ref an earlier same-command fetch names; any target already on the remote default is a sync.                                                                                                                                                                                                                                                                             |
| I2      | c1c0461c0 | `--ff-only` wins over every rebase request; a source-less rebasing pull counts only when `<default>@{u}..<default>` is non-empty (unknown upstream: counts).                                                                                                                                                                                                                                                                                                                                                                                                                             |
| I3      | 8d1a6b00d | Regression tests: `rebase main topic` / `--onto` from main allowed, `rebase topic main` from a topic found (code landed with C1, `_rewritten_branches`).                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| I4      | 422bef429 | `--repo[=]`, URL of a configured remote mapped to its name, no-refspec pushes via `remote.<r>.push` then `push.default`, glob refspecs. No fetched base: whole first-parent history judged (`--remotes` exclusion removed), `DirectCommit.base_unknown`, deny text says fetch first. Shared `direct_commits_in_range(repo, tip, base, policy)` and `describe_direct_commits` moved into `default_branch_landing` for the hook.                                                                                                                                                           |

Commit shas are before any later merge; `git log --oneline` on the branch shows them.

Tests: `tests/unit/utils/test_branch_simulation.py`, `test_default_branch_landing.py`,
`tests/unit/handlers/pre_tool_use/test_ancestry_preserving_merge.py`, `test_squash_routes.py`:
367 passed. ruff, black, mypy clean on the touched files.

## Left: the pre-push hook (Task 2.6)

1. **Handler method** on `AncestryPreservingMergeHandler`: `pre_push_commits(repo, lines)`
   that returns `[]` when `_allow_direct_commits`, else for each stdin line
   `<local ref> <local sha> <remote ref> <remote sha>`: skip an all-zero local sha (delete),
   skip a remote ref other than `refs/heads/<self._default_for(repo)>`, base = remote sha
   when non-zero and present locally (`cat-file -e`), else None (fail closed), then
   `direct_commits_in_range(repo, local_sha, base, policy)` with the same `LandingPolicy`
   `_pushed_direct_commits` builds (factor that into `_policy()`).
2. **CLI verb** (pattern: `daemon/plans_cli.py` `register_plans_parser`, registered in
   `cli.py` ~15441): `hooks-daemon pre-push-guard <remote> <url>`. Build the handler from
   `_project_config(repo)` (cli.py ~7250) with `apply_handler_options` like cli.py ~3587;
   disabled handler -> exit 0; warn mode -> print, exit 0; block -> print
   `describe_direct_commits(...)` to stderr, exit 1.
3. **Hook install** like `plans_meta._install_hook` (own `<common git dir>/hooks` only,
   else "manual"; existing non-marker `pre-push` renamed `pre-push.local`, run first with
   the same stdin and args, its failure aborts; marker line; launchers tried in
   `utils.cli_command.launcher_spellings()` order relative to `git rev-parse --show-toplevel`;
   no launcher found -> exit 0 with a warning so a clone without the daemon still pushes).
   Add it to the controller's deferred startup list (`daemon/controller.py` ~508) and to
   `hooks-daemon repair` the same way.
4. **Test** with a real repo + bare remote + a real `git push` (direct commit refused,
   `--no-ff` merge allowed, plan-only commit allowed, a chained `pre-push.local` that fails
   still aborts, delete push allowed).
5. Update PLAN.md Task 2.6 to done.
