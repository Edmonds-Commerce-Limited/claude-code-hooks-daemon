# Review r5: Task 2.3 prep and the Task 2.4 manual-hook report

Delta: `git diff 2e94bfc92..3a4fdffea` (0661ca4f8, 7ca16ab31, c7dfddc8e, 3a4fdffea).
Reviewer: opus, read-only. Targeted tests run: the CI test, the asset checker, the
`test_plans_cli.py` new classes (53 passed), and `test_mkplan_hybrid.py -k "Unmounted or no_daemon"` (4 passed).

## Verdict: APPROVE, with the risks below filed as follow-ups

No bug blocks the merge. Every claimed path behaves as described. Template and
deployed `mkplan.bash` are byte-identical. The new verb tests fail without the fix:
`index-add` raised before, and the others did not name `plans mount`. The CI matcher
tests show that the check can fail.

## Findings

### R1 (risk, 75%): `--journal` for a TREE plan now dies in a hybrid checkout with no CLI
`CLAUDE/Plan/mkplan.bash:744` calls `resolve_meta_dir` unconditionally, before it
checks whether the tree scan already found the plan. Line 489 now `die`s when no CLI
is found. Before this change it returned 0.
Scenario: hybrid config, `bin/hooks-daemon` missing or not executable. Run
`mkplan.bash --journal 649 finding body.txt`. Plan 649 is a real tree folder, yet the
run exits with "no hooks-daemon CLI was found". The old
`test_no_daemon_cli_means_tree_behaviour` was rewritten to a tree project, so no test
covers this path. The same order also starts Python twice (`query storage`,
`query worktree`) on every journal entry for a tree plan.
Fix: call `resolve_meta_dir` only inside `if [[ ${#matches[@]} -eq 0 ]]` (the code
after it reads `meta_dir` only to decide whether to commit on plans, which a tree
match never needs). Add a test: hybrid with no CLI, journal a tree plan, exit 0.

### R2 (risk, 70%): the copy-paste advice names a command that is not on PATH and leaves out `--project-root`
`src/claude_code_hooks_daemon/daemon/plans_cli.py:64-69`. The same problem already
exists at `:57-59`. `plans_meta.py:296` has `run: hooks-daemon plans mount`.
`which hooks-daemon` finds nothing in this container. The CLI is `bin/hooks-daemon`,
or `.claude/hooks-daemon/bin/hooks-daemon` in a client project. The daemon's own
stamp hook (`plans_meta.py:150-156`) resolves a launcher and passes `--project-root`.
The advised line does neither.
Scenario: a project with `.githooks/` pastes the advised line into its commit-msg hook.
A sh hook gets `hooks-daemon: not found`. Without `set -e` every commit stays
unstamped, and the user believes the gap is fixed. With `set -e` every commit fails.
Fix: render with `daemon_cli_command(...)`, as the SessionStart advisory does. For the
hook snippet, give the launcher loop from `_STAMP_HOOK_TEXT`, or the absolute launcher
path plus `--project-root "$(git rev-parse --show-toplevel)"`.

### R3 (risk, 65%): worktree vs main checkout read the config from different places
`mkplan.bash:482` and `load_plans_meta` (`plans_meta.py:233`) read the config of the
CURRENT checkout. `meta_spec_for_checkout` (the SessionStart advisory, and the
meta-worktree protection in branch sweeps) reads the MAIN checkout's config.
Scenario A, now: this branch's worktree says hybrid and `/workspace` (main) says tree.
Any `mkplan.bash <name>` run in this worktree before merge mounts `untracked/plan-meta`
under `/workspace` and creates a local `plans`. `/workspace` tooling then sees
`spec is None` and does not treat that worktree as protected.
Scenario B, after merge: a seat's sub-agent worktree on a branch forked before the
flip still says tree. `mkplan.bash` there writes the plan into the tree. It numbers
from `max(counter, fs, origin/main tree)`, and `meta_highest` is 0, so a number another
seat already used on `origin/plans` can be reused if this clone's counter lags.
Fix: decide storage from one place. Make `load_plans_meta` and the mkplan text check
read `_main_checkout()`'s config, or have tree mode also count `origin/plans` when that
ref exists. At minimum, do not run `mkplan.bash` create in the build worktree before
merge, and add a note to the post-merge step.

### R4 (risk, 55%): the CI test only examines `push`
`tests/integration/test_ci_ignores_plans_branch.py:50-62`. A `create` trigger runs
when `plans` is first pushed. A `pull_request` with no branch filter runs on a PR from
`plans`. Neither event is checked, so the test would still pass while
`gh run list --branch plans` is non-empty. None exist today. Also: `!pattern`
negations are matched as literals, so `branches: ['**', '!plans']` is a false positive
(conservative, harmless). `[...]` and `+` glob syntax is treated as literal, which is a
false negative that is unlikely in practice.
Fix: flag `create` (and `delete`) events with no `branches` filter. Handle a leading
`!` by evaluating the patterns in order, as GitHub does.

### N1 (nit): the stamp message names the wrong remedy for a `commit-msg.local` collision
`plans_cli.py:65-68`. When `manual` comes from an existing `commit-msg.local`
(`plans_meta.py:571-572`), the remedy is to merge or remove the `.local` file, not to
edit "your own commit-msg hook". `manual` is also returned for a `core.hooksPath`
OUTSIDE the work tree (`plans_meta.py:563`), but the message says "inside the work
tree". DESIGN.md:124 says an outside directory chains. Fix: carry the reason in
`MountReport` and word the message per reason, or align DESIGN.

### N2 (nit): a mistyped journal number in an unmounted checkout triggers a full mount
`mkplan.bash:748-750`. The mount is a network `ls-remote`, a worktree add and a hook
install, done before "no plan folder found". Offline, the error becomes "cannot reach
origin to look for plans" instead of not-found. Acceptable. Optionally say why the
mount was attempted.

### N3 (nit): the mounted check is shallower in the advisory than in the verbs
`plan_workflow_asset_checker.py:71` uses only `is_dir()`. `_require_mounted` also
checks `_is_meta_worktree`. A leftover non-worktree directory silences the advisory,
while the verbs still refuse.

## Concurrent first mount (question asked)
This converges. The root commit is deterministic (`plans_meta.py:105-117`: fixed tree,
identity, date and message), and the seed upgrade is deterministic as well. Two seats
that both create the orphan before `origin/plans` exists produce the same root sha, and
`plans push` merges on rejection (T9). What is not handled, just as in tree mode, is
that two seats can take the same number in that window. This happens only if both run
mkplan before either pushes. The post-merge live step does not order this. Ordering it
would mean pushing `plans` from the owner's checkout before announcing the merge.
Suggest adding "push `plans` immediately after merge, before other seats pull" to the
unticked item.

## Positive
- Config check before CLI check: a hybrid config with no CLI dies before the lock and
  before the counter (the test asserts the counter stays at 208).
- The `_require_mounted` message is uniform across the four verbs and is tested for no
  traceback.
- The matcher is tested in both directions, including the bare `on` key read as `True`.
