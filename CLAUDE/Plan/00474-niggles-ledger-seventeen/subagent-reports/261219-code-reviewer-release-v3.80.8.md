# Code Review: release v3.80.8 (Step 10 gate)

VERDICT: CHANGES REQUESTED

Scope: `git diff v3.80.7..f7a053268 -- src/ .claude/project-handlers/ scripts/` plus the tests beside it
(47 files, +8684/-198, about 3090 of those lines being the `v3.80.8.json` config surface). #949 was not
merged when this review ran and is not covered.

Issues found: 1 blocking, 1 important, 1 minor, 1 suggestion.

Probe scripts (keep them as evidence; they sit in scratch, so copy them into a plan folder before the
24-hour sweep):

- `untracked/scratch/review-3808/probe_rm_globstar.py`
- `untracked/scratch/review-3808/probe_rm_doubt.py`

## Blocking

### B1. `rm -rf **/<name>` walks the whole tree, with no deadline, inside `matches()` (#910) (confidence 90)

**Location:** `src/claude_code_hooks_daemon/core/rm_worktree_targets.py:164-171` (`_targets_of`, the glob
branch). It is reached from `destructive_git.py:3850` (`matches()`) through `_rm_verdict` and then
`_rm_worktree_verdict` (`destructive_git.py:1254`). Nothing on that path sets a deadline.

**Problem:** a glob target is expanded with `Path(full.anchor).glob(pattern)`. pathlib reads `**` as a
recursive wildcard. Bash without `globstar` (the default for the Bash tool) reads `**` as `*`, which goes one
level deep. So the reading is wrong, and it is also unbounded. The walk runs on every PreToolUse Bash call
that holds a recursive `rm`, before `git worktree list` is even asked, so the hook pays for it whether or not
any worktree is involved.

**Evidence (measured on this host):**

- `rm -rf */__pycache__` from this worktree: 0.00s, 2 targets.
- `rm -rf **/__pycache__` from this worktree: 0.31s, 150 targets. Bash would remove 2 of them.
- `rm -rf **/__pycache__` with cwd `/workspace` (the main checkout, which holds every worktree and venv):
  did not finish within `timeout 90`, killed with exit 124.

**Failure scenario:** an agent in the main checkout types `rm -rf **/__pycache__` or `rm -rf **/*.egg-info`
(both ordinary cleanups). The destructive_git hook spends more than 90 seconds walking the whole tree. The
hook call times out, so the agent's Bash call stalls or errors, and the guard gives no judgement at all. The
same walk also counts as targets paths that bash would never remove.

**Fix:** expand globs the way bash does by default:

- Rewrite each `**` path component to `*` before calling `glob()`, or use a per-component expansion that
  never recurses.
- Alternatively, treat a `**` word as a doubt over its literal prefix (`_literal_prefix`), the same way other
  unreadable words are handled.

Also run `recursive_rm_targets` under the same `git_deadline` / time budget that the judge already uses, so
that no target reading can stall the hook. Add a test asserting that `rm -rf **/x` yields only the one-level
matches.

## Important

### I1. Any `rm -rf "$var"` is denied when the cwd holds a worktree, which includes this project's main checkout root (#910) (confidence 80)

**Location:**

- `src/claude_code_hooks_daemon/core/rm_worktree_targets.py:101-113`: `_literal_prefix` makes a target with
  no literal leading directory a doubt over the whole cwd.
- `src/claude_code_hooks_daemon/handlers/pre_tool_use/destructive_git.py:1280-1292`: any doubtful worktree
  leads to a deny as unverifiable.

**Problem:** worktrees live under the repository root (`untracked/worktrees/`, `.claude/worktrees/`), so
from the main checkout every pure-variable target counts as a doubt over every registered worktree. The
probe built that layout and got:

| Command                               | Verdict |
| ------------------------------------- | ------- |
| `rm -rf "$TMPDIR_X"`                  | DENY    |
| `tmp=$(mktemp -d) && rm -rf "$tmp"`   | DENY    |
| `for d in a b; do rm -rf "$d"; done`  | DENY    |
| `rm -rf build`                        | allow   |
| `rm -rf /tmp/whatever`                | allow   |

Each deny comes back as R-GIT-WORKTREE-REMOVE-FORCE "could not be verified as safe".

The test suite does not cover this layout:
`test_a_pure_variable_target_is_allowed_when_no_worktree_is_under_the_cwd`
(`tests/unit/handlers/pre_tool_use/test_destructive_git_rm_worktree.py:238`) only passes because the fixture
worktree is created outside the repository.

**Why it matters:** ARCHITECTURE.md's threat model says a guard that adds false positives on ordinary commands
to catch one unusual shape is itself a defect. A careless agent removing a temporary directory through a
variable is a common shape. A careless `rm -rf "$WT"` aimed at a worktree is the rare one.

**Fix (pick one, then add a test with the worktree under the repository root):**

- (a) A target with no literal leading directory (`$X`, `"$tmp"`, `$X/a`) is allowed with an advisory naming
  the worktrees it might reach. A doubt with a literal prefix that holds a worktree (`untracked/worktrees/$N`,
  `"$HOME"/...` already expands) stays a deny.
- (b) Resolve variables assigned earlier in the same command (`tmp=$(mktemp -d)`), counting a command
  substitution as "not a worktree path". Keep the deny only for variables whose value is unknown and whose
  literal prefix holds a worktree.

## Minor

### M1. `ci_batching_guard` sits in the Advisory band but is a terminal blocking handler, and its comment says otherwise (#674) (confidence 85)

**Location:** `.claude/project-handlers/pre_tool_use/ci_batching_guard.py:584-586`
(`# 61 - a free slot in the workflow band` / `priority=61`).

**Problem:** the HANDLER_DEVELOPMENT.md Priority Guide and `constants/priority.py` define the bands as
Workflow 36-55 and Advisory 56-73 (`priority.py` docstring: 56-65). 61 is in the Advisory band. The comment
claims the workflow band, and the handler is `terminal=True` with the `blocking`/`workflow` tags.

**Failure scenario:** a reader trusting the comment picks a neighbouring "workflow" number for a related
gate and puts it in the advisory band too. The handler also runs after advisory handlers it should precede,
and that ordering contradicts the documented band.

**Fix:** move it to a free number in 36-55. The collision test
`tests/integration/test_project_handler_priority_collisions.py` checks that the slot is free. Correct the
comment to match.

## Suggestions

- `src/claude_code_hooks_daemon/core/branch_ladder.py:139-147` (`LadderThrottle.clear`): called for every
  non-pressing pool on every quiet tool call. It avoids the write, but `read_state(path)` still reads the disk
  once per pool per call. Remember in memory which (session, pool) pairs are known clear on disk, so the read
  happens once per session and pool after a restart rather than on every call. Severity: suggestion (cost
  only, no wrong verdict).

## Checked and found sound

- **#922:** park defaults to record-only (`models.py`, `init_config.py`, CLI help agree). A clear pushes only
  when `remote_holds_tip` holds the park on the resolved push target. `_told_already` keys on ladder levels
  rather than text, `forget_told` plus the throttle clear on compact/clear, `SessionChangeTracker` has a
  locked FIFO eviction, and the teammate advisor uses task-id identity. Tests exist for each.
- **#928:** `compute_inventory` intersects the cherry-unique sets across bases and unions reachable objects.
  `without_subject` drops the branch's own refs. Request and delete use the same `also` set. A moved base
  between reads raises, and a failed fetch is stated in the prompt. Delete never fetches. All of these fail
  closed.
- **#930:** `conceded_removals` reads a linked worktree's ledger only as committed at HEAD, so an
  uncommitted edit cannot count as proof. A damaged ledger proves nothing. A branch worktree counts only its
  own branch's removal. A reap cleared only by a concession keeps the branch. Symlinks are unlinked and never
  followed, and only `untracked/<name>.log` counts as a log.
- **#910 otherwise:** an unreadable `git worktree list` (timeout or error) is denied, which is documented as
  intentional. A missing cwd fails open, which is logged and documented. Each reached worktree goes through
  the same `_add_worktree` judgement as `git worktree remove`.
- **#674:** the fail-open paths (gh unreachable, invalid settings) are documented and match the throughput
  role. The memo is keyed on payload identity, so it is safe under concurrent dispatch.
- No debug code, leftover TODOs, QA suppressions or unnamed magic numbers in the diff.

## Re-check of 7caf1daba

VERDICT: CHANGES REQUESTED

Targeted tests: `tests/unit/core/test_rm_worktree_targets.py` and
`tests/unit/handlers/pre_tool_use/test_destructive_git_rm_worktree.py` give 142 passed.

| Finding | Status |
| ------- | ------ |
| B1      | Fixed  |
| I1      | Partly fixed; one variant still denies (below) |
| M1      | Accepted |
| Suggestion | Withdrawn |

**B1 (fixed).** I ran the probe from `/workspace` with `PYTHONPATH` pointing at the worktree's `src`:

| Command                      | Time   | Targets |
| ---------------------------- | ------ | ------- |
| `rm -rf **/__pycache__`      | 0.001s | 3       |
| `rm -rf */__pycache__`       | 0.002s | 3       |
| `rm -rf ***/**/*.egg-info`   | 0.008s | 0       |

Before the fix, the first command ran past 90s. With every run of stars collapsed to one, each glob component
lists one directory level, so the cost is the same as bash's own expansion of the word. A separate time budget
is not needed.

**I1 (still open for one variant).** Probe: `untracked/scratch/review-3808/probe_rm_doubt2.py`. It uses a
repository with a dirty worktree at `untracked/worktrees/lane` and judges each command from the repository
root.

These are now correct:

| Command                                   | Verdict  |
| ----------------------------------------- | -------- |
| `rm -rf "$TMPDIR_X"`                      | advisory |
| `tmp=$(mktemp -d) && rm -rf "$tmp"`       | advisory |
| `for d in a b; do rm -rf "$d"; done`      | advisory |
| `d=untracked/worktrees/lane; rm -rf "$d"` | deny     |
| `rm -rf untracked/worktrees/$N`           | deny     |
| `rm -rf untracked/scratch/x-$$`           | allow    |

These are still wrongly denied:

| Command                 | Verdict |
| ----------------------- | ------- |
| `rm -rf build-$VERSION` | DENY    |
| `rm -rf "out_${NAME}"`  | DENY    |

**Location:** `src/claude_code_hooks_daemon/core/rm_worktree_targets.py:124-136` (`_literal_prefix`, the
`if not literal: return _placed(base)` branch), reached from `_targets_of`'s non-`$`-led unreadable branch
(about line 196).

**Cause:** the word has no directory part, and its variable sits inside the final name after a literal stem.
`_literal_prefix` therefore returns the whole cwd as the doubt, and every worktree anywhere below the cwd is
denied as unverifiable. But `rm -rf build-$V` can only reach a worktree that is `cwd/build-*` itself, or
lies under it.

**Failure scenario:** from this project's main checkout root, `rm -rf build-$VERSION` or `rm -rf "dist_${ver}"`
is denied with R-GIT-WORKTREE-REMOVE-FORCE "could not be verified". This is the same false-positive class as
I1, through a different word shape.

**Fix:** in the final component, replace each unreadable part with `*`, glob it under the literal prefix
(`build-*` in the cwd), and make the doubts only those matches. A word whose final component is led by a
substitution stays a variable doubt. Add a test with a worktree under the repository root asserting that
`rm -rf build-$X` is allowed and `rm -rf lan$X` (which can match the worktree `lane`) is denied.

**M1 (accepted).** The comment at `ci_batching_guard.py:584-588` now states the real band and why the
handler is there. A slot at 61 runs after every safety and workflow deny and before nothing that denies, so
no verdict changes. I do not know of a better free slot.

**Suggestion, branch_ladder.py:146 (withdrawn).** Measured on this host at load about 30, over 2000
iterations each:

| Case                    | Cost of `LadderThrottle.clear` on all 3 pools |
| ----------------------- | ---------------------------------------------- |
| No state file           | 182 µs per tool call                           |
| Empty state file exists | 269 µs per tool call                           |

That is negligible next to the cost of dispatching a hook.

## Second re-check of 3ae25789f

VERDICT: APPROVED

**I1 (fixed).** I re-ran `probe_rm_doubt2.py` against the worktree code. `rm -rf build-$VERSION` and
`rm -rf "out_${NAME}"` are now allowed. The other seven commands keep their earlier verdicts.

An extra probe checked commands that can match a worktree at `lane` directly under the repository root:

| Command                 | Verdict  | Why |
| ----------------------- | -------- | --- |
| `rm -rf lan$X`          | deny     | The stem can match the worktree |
| `rm -rf l$(echo a)ne`   | deny     | The stem can match the worktree |
| `rm -rf build-$V`       | allow    | No worktree matches `build-*` |
| `rm -rf "${P}ane"`      | advisory | A leading variable, as designed |

Targeted tests: `tests/unit/core/test_rm_worktree_targets.py` and
`tests/unit/handlers/pre_tool_use/test_destructive_git_rm_worktree.py` give 149 passed.

No open findings remain.
