# Worktree

**Read first:** [CLAUDE/core/Worktree.core.md](core/Worktree.core.md) — the daemon's core
guidance for this subject, and the baseline everything below extends.

That file is DAEMON-owned: it is refreshed on every daemon upgrade and
overwritten wholesale, so never edit it and never copy its content here. This
file holds only what is specific to this repository — the daemon's own
self-install source checkout — so nothing below repeats what the core states.

## Provisioning a Worktree in This Repo

This repository IS the daemon's source checkout (self-install mode — see
[SELF_INSTALL.md](SELF_INSTALL.md)), so the core document's Critical Rule 3
("Daemon Installation Per Worktree") means something concrete here: building
this project's own fingerprint-keyed Python venv, editable-installed against
the worktree's own `src/`, rather than installing a separately-packaged
dependency.

**Always use `./scripts/setup_worktree.sh`** rather than hand-rolling a venv
or following the core document's generic two-step (`git worktree add`, then
separately reinstall). This script does both steps together:

```bash
# Create a parent worktree from main (worktree + venv + editable install together):
./scripts/setup_worktree.sh worktree-plan-00042

# Create a child worktree from a parent (same, based on the parent branch):
./scripts/setup_worktree.sh worktree-child-plan-00042-handler-a worktree-plan-00042
```

What it does:

1. Validates the branch name (must start with `worktree-`)
2. Creates the git worktree under `untracked/worktrees/`
3. Creates the fingerprint-keyed venv (`untracked/venv-{slug}-py{MM}-{fingerprint}/`
   — see the "Venv layout" section in [SELF_INSTALL.md](SELF_INSTALL.md)) via
   `ensure_venv`
4. Syncs the dev extras (pytest, ruff, mypy...) into that venv from `uv.lock`
   (`uv sync --frozen --all-extras`) and proves `import pytest` works —
   `ensure_venv` alone builds the runtime venv a client install needs, which
   cannot run QA
5. Verifies the editable install points at the worktree's own `src/`
6. Creates the daemon's `untracked/` directory
7. Writes `.claude/hooks-daemon.env` (see below)
8. Prints an agent prompt template

## Small Batches: How Many Branches, and for How Long

Work branches are few and short-lived. This section is the one home for these
rules; other documents point here. Ledger 00466 ended with 21 unmerged branches,
most of them 139 to 650 commits behind `main`, some through 9 to 20 review
rounds, and nine that were superseded copies of newer branches. Each rule below
answers one of those failures.

- **At most 10 open work branches at once.** This is the daemon's WIP cap
  (`branches.wip.cap`), and `branch_creation_guard` enforces it: an 11th
  creation is denied until one merges, is parked, or is deleted. Every
  non-default branch counts, local and remote, including a branch whose
  worktree is gone.
- **Each sub-agent pushes its work branch before it stops.**
  `branch_subagent_stop_guard` refuses a sub-agent stop that leaves commits no
  remote holds, because a commit that exists only in a worktree is lost with
  the workspace.
- **Finish before starting.** A branch merges or is dropped within its batch.
  An unmerged branch falls behind `main`, and its merge cost grows with every
  commit it misses.
- **Finish, do not park.** Work in progress is finished, not set aside. A
  branch is parked (`branch-park <name> --reason ...`) only when it is
  genuinely blocked, and the reason names the blocker: who or what it waits
  on. A parked branch's blocker is worked on until it clears; a park is never
  a place to leave work. When a session's notices list dormant or parked
  branches, taking that work on comes before starting anything new.
- **A branch that will never merge is deleted, not kept.** This is a standing
  rule, not a question for the owner: record why in the plan or ledger entry,
  then follow "Dropping is a deletion" below.
- **Dependency updates merge as a matter of course.** Dependabot pull requests
  are worked by [Routine 00003](Routine/00003-dependency-updates/ROUTINE.md):
  a green one is merged, a red one is fixed in a worktree. They are never
  left open waiting for permission.
- **A finding gets a plan.** A defect noticed along the way and not fixed in
  the current branch is filed with `CLAUDE/Plan/mkplan.bash` (after the dedupe
  scout), never left in a report or a reply.
- **The review cap is 3 rounds.** After the third, merge what is sound, or drop
  the branch. A fourth round is not the fix.
- **Dropping is a deletion.** Record the reason in the ledger entry the branch
  was working, then remove its worktree and delete the branch, locally and on
  the remote. Keep no archive branches and no archive tags. Push the branch
  first if no remote holds its tip: `git branch -D` is allowed once one does,
  and a tip no remote holds would lose its commits. No recovery copy is kept:
  merged means done and safe; see "Branch Practice" in
  [core/Worktree.core.md](core/Worktree.core.md).
- **Ledger entries are recorded on `main`, never on a work branch.** A branch
  changes an existing entry's status only. Entries written only on a branch are
  lost when the branch is dropped, which is how ledger 00466's N53 and N253
  branches ended up holding entries `main` never had.

## Worktree Hygiene: Has Value, Keep; No Value, Remove

Worktrees follow the branch rule above, and the daemon decides which is which
(Plan 00646). An agent never asserts that a worktree is empty, and never
deletes one by hand.

- **One verdict per worktree.** `bin/hooks-daemon worktree-reap` prints it,
  and `branch-sweep --clean --apply` and the session-start and stop lines read
  the same function (`core/worktree_verdict.py`). The verdict is one of:
  - `keep: unmerged | unpushed | dirty | live-process | young`;
  - `remove: lossless`;
  - `human: <reason>`.
- **Removal is by proof.** A `remove: lossless` worktree is removed by
  `worktree-reap --reap`, or by the sweep after its branch merges. The tip, the
  changed paths and the untracked set are read again just before the removal,
  and any change keeps the worktree. The sweep removes one that holds ignored files
  (caches, build output, scratch, a local settings file) whole: the scratch moves into the
  main checkout's `ttl-24h`, every other ignored file is deleted. It waits until nothing has
  been written in the worktree for an hour. `worktree-reap --reap --whole` does the same,
  with the same wait, for every done worktree when you run it, and `--whole` alone lists
  what that would remove; a plain `--reap` keeps one
  that holds ignored files. An untracked file that is not ignored always keeps it.
- **After every merge** run `bin/hooks-daemon branch-sweep --clean --remote --apply`.
  A merged worktree it keeps names its reason: a live process, a git lock, a
  tracked change, or files a removal would lose, with the `--whole` command for ignored ones.
- **This checkout is shared by a container and its host.** Worktree links are
  recorded under `/workspace/...`, so from the host every container worktree
  looks `prunable`. Such a record is `foreign-side`: it is judged and removed
  only from the side whose path it is. A bare `git worktree prune` is denied
  while one exists (`R-GIT-WORKTREE-PRUNE-OTHER-SIDE`). Use
  `bin/hooks-daemon worktree-prune`, which spares those records.
- **Across projects**, `bin/hooks-daemon project-census` reports every
  project's branch and worktree state read-only. Its roots live in a
  gitignored local file, never in `.claude/hooks-daemon.yaml`.

## Which Daemon Answers a Worktree's Hooks

The daemon that answers a hook is the one belonging to the checkout whose
`.claude/hooks/*` Claude Code ran, and that depends on how the session started:

- **A session whose project directory is the worktree** (Claude Code started
  inside it) runs the worktree's hooks via `$CLAUDE_PROJECT_DIR`. `init.sh`
  derives `PROJECT_PATH` from its own location (`init.sh:1196-1204`), sources
  that checkout's `.claude/hooks-daemon.env` (`:1213-1216`), and builds the
  socket under `$HOOKS_DAEMON_ROOT_DIR/untracked` (`:1510`, `:1526`). The
  worktree's own daemon answers.
- **A sub-agent in a harness-created worktree** (`isolation: worktree`) is a
  child of a session whose project directory is the MAIN checkout, so its
  hooks are main's and main's daemon answers. A harness worktree whose
  `.claude/hooks-daemon.env` is a symlink to main's file with a literal
  `HOOKS_DAEMON_ROOT_DIR` (Plan 00474 N369) resolves main's root even when
  `init.sh` runs from the worktree.

The rest of this section covers the first case. Two things have to be true for
a worktree's `.claude/hooks/*` to reach the daemon running in THAT worktree,
and both are handled for you.

**`.claude/hooks-daemon.env` must exist in the worktree.** It is gitignored,
so `git worktree add` never brings it across, and `init.sh` only enters
self-install mode when it is present. Without it `HOOKS_DAEMON_ROOT_DIR` falls
back to `.claude/hooks-daemon`, no daemon is found there, and every wrapper
answers with its "Hooks daemon not installed" fallback. `setup_worktree.sh`
writes it. The file's content is checkout-agnostic
(`HOOKS_DAEMON_ROOT_DIR="$PROJECT_PATH"`, expanded by `init.sh` at source
time), so a worktree created another way can be fixed by re-running the setup
script — never by copying the file from another checkout, which
`worktree_file_copy` blocks and which would carry that checkout's edits.

**The relay hot path is scoped to the checkout it was generated for.** The
generated guard in each `.claude/hooks/<event>` bakes absolute literals on
purpose — it is a zero-spawn hot path — so a worktree inherits the MAIN
checkout's socket path with the tracked file. The guard therefore also tests
`${BASH_SOURCE[0]}` against the hooks directory it was generated for: outside
that checkout it declines the relay and falls through to `init.sh`, which
computes this worktree's own project-scoped socket. No environment override is
needed, and `HOOKS_DAEMON_RELAY_BINARY` is not a workaround for anything.

The cost is one legacy-transport round trip per hook in a worktree, and the
same applies when a hook is invoked by a RELATIVE path even in the main
checkout (Claude Code itself always invokes them absolutely, via
`$CLAUDE_PROJECT_DIR`). A slower answer from the right daemon is the trade
being made.

This declined relay is deliberate, so it sets no marker and the answers carry
no warning. The main checkout's guard behaves differently when the relay is
enabled and its socket exists but the binary is missing or cannot run: it
falls through to `init.sh` with `HOOKS_DAEMON_RELAY_UNUSED` set, every handler
still judges the call (a broken binary never runs a call unguarded and never
changes a verdict), the daemon appends one `WARNING:` line naming the binary
and `bin/hooks-daemon transport on` to every relay-eligible answer, and session
start repairs the binary in the background, once per cause, reporting a failed
repair at every session start. Full behaviour: the transport section of
[docs/guides/HANDLER_REFERENCE.md](../docs/guides/HANDLER_REFERENCE.md).

Verify with a probe rather than by inspection — the wrong-daemon failure is
silent, and its answer looks exactly like the right one:

```bash
printf '{"tool_name":"Bash","tool_input":{"command":"true"},"hook_event_name":"PreToolUse","session_id":"probe","synthetic_source":"manual-probe"}' \
  | bash .claude/hooks/pre-tool-use
./bin/hooks-daemon logs -n 5   # the probe's session_id appears in THIS worktree's log
```

`./bin/hooks-daemon probe PreToolUse --json '{"tool_name":"Bash","tool_input":{"command":"true"}}'`
does the same through this checkout's entry point, and prints the session id
to look for. Either way the payload carries `synthetic_source`, so the
verdict log does not count the probe as an agent's tool call (see
[DEBUGGING_HOOKS.md](DEBUGGING_HOOKS.md#probing-a-handler-by-hand-hooks-daemon-probe)).

A not-installed answer names the checkout it is answering for, so an answer
about another checkout is visible in the response itself.

**The worktree's daemon does not regenerate `CLAUDE.md` on restart.** In the
main checkout a restart rewrites the `<hooksdaemon>` block (uncommitted;
the daemon never commits it). In a linked worktree that write would land on the
worktree's branch while main's land on main, so the two generated blocks
conflicted on every merge back. The startup injection therefore skips a linked
worktree (it logs why), and the branch carries only the work done there; the
block is regenerated on main, for the merged code, on the first restart after
the merge. `./bin/hooks-daemon regenerate-docs` still writes it in a worktree
when asked.

**The worktree's daemon idles out while you work, and QA copes.** A session
working in a worktree on behalf of a main-checkout session (a sub-agent, see
"Which Daemon Answers a Worktree's Hooks") sends its hooks to the main
checkout's daemon, so the worktree's own daemon sees no traffic and stops after
`idle_timeout_seconds`.
`llm_qa.py` starts it again, just before each check that probes it (every
`ToolConfig` with `live_daemon=True`), and prints a `DAEMON STARTED` line; it
never restarts a running one, so a stale daemon still fails `smoke_test`'s
freshness check. No keep-alive loop is needed during a long run.

**Never hand-build the venv** (e.g. `python3 -m venv untracked/venv`): that
produces the retired pre-v3.7.0 layout, and the fingerprint-aware venv
resolver refuses it — every `bin/hooks-daemon` call then exits telling you to
reinstall.

`./scripts/validate_worktrees.sh` runs this project's full QA suite
sequentially across all (or one named) worktree, checking the venv and
editable install first. It is not a step of any everyday workflow: the full
suite is a release step ([QA.md](QA.md), "QA Tiers"), and in a sub-agent this
script is denied along with every other full-suite command.

```bash
./scripts/validate_worktrees.sh                     # all worktrees
./scripts/validate_worktrees.sh worktree-plan-00042 # one worktree
```

## Why `claudeMdExcludes` Skips Worktree-Root `CLAUDE.md`

A sub-agent rooted at the main checkout loads the root `CLAUDE.md` at launch.
A subdirectory `CLAUDE.md` loads on demand, at the first read of a file under
that directory, so the first read inside a worktree injects that worktree's
copy of the same root file (about 119 KB, roughly 30,000 tokens) on top of the
copy already loaded. On Plan 00558 this pushed several worktree agents to their
context budget before they wrote any code (GitHub #156, Plan 00561).

`.claude/settings.local.json` therefore sets `claudeMdExcludes`, an array of
globs matched against absolute file paths:

- `**/untracked/worktrees/*/CLAUDE.md` (worktrees from `scripts/setup_worktree.sh`)
- `**/.claude/worktrees/*/CLAUDE.md` (worktrees from the WorktreeCreate handler)

Only the worktree-root `CLAUDE.md` is skipped. A worktree's nested files
(`src/CLAUDE.md`, `tests/CLAUDE.md`, `CLAUDE/CLAUDE.md`, and the rules files) still
load on demand. The setting takes effect live, with no restart.
`tests/integration/test_worktree_claudemd_excludes.py` fails when a worktree
root the daemon creates has no matching glob, so a new worktree location must
add its exclusion.

## Running This Project's QA Suite Inside a Worktree

Wherever the core document says "run this project's test/QA suite", the
concrete command in this repository is the targeted one, for the sub-agent and
the coordinator alike:

```bash
./scripts/qa/llm_qa.py changed   # targeted QA, in the worktree that holds the change
```

A sub-agent hands over targeted results and a commit hash. The coordinator
merges every ready branch `--no-ff` into ONE integration worktree created from
current `main`, runs `llm_qa.py changed` over the combined head, and lands
that head's SHA (never the branch name) on `main` with a merge commit,
`git merge --no-ff`: never a fast-forward, rebase, cherry-pick or squash. If `main`
moved meanwhile, merge it into the integration branch and run `changed` again.
A branch with no targeted result of its own gets the static checks in
[QA.md](QA.md), "Before Merging: the Coordinator's Check", first.

The full suite (`llm_qa.py all`) is not part of this. It runs once, on the main
thread, when a release is prepared. [QA.md](QA.md), "QA Tiers", is the one home
of the tiers; "The Batched Integration Gate" there is the mechanism for when the
full gate is run on an integration branch. The host-wide lock queues every
`llm_qa.py` run, so runs never overlap, which is also what stops the collisions
below.

## Concurrent QA Limitation (Critical)

The core document's "Concurrent Verification Across Worktrees" section is a
general warning; this project has two concrete, observed failure modes when
QA runs collide because two runs share a worktree (rather than each running
in its own isolated worktree):

1. **Daemon socket collisions** — `test_daemon_smoke.py` starts and stops
   daemons that compete for socket paths, producing `FileNotFoundError` or
   `AssertionError: Daemon still running after stop`.
2. **MyPy cache corruption** — concurrent mypy processes writing to a shared
   `.mypy_cache` produce spurious type-checker failures (e.g. `Library stubs not installed for "jsonschema"`).

Use `./scripts/validate_worktrees.sh` to run QA sequentially, or make sure
every concurrent run has its own worktree (own venv, daemon socket, and test
isolation) — that combination is safe.

## Repo-Specific Pitfall: Skipping `setup_worktree.sh`

```bash
# No venv is created, so nothing can import the package
git worktree add untracked/worktrees/worktree-plan-00042 -b worktree-plan-00042
cd untracked/worktrees/worktree-plan-00042
pytest tests/  # ModuleNotFoundError: No module named 'claude_code_hooks_daemon'
```

Fix: always create worktrees with `./scripts/setup_worktree.sh`, which builds
the worktree and its venv together.

The worse variant is a worktree whose `untracked/venv` is a SYMLINK to the
main checkout's venv: the package then imports from `/workspace/src`, so the
worktree's tests silently exercise main's code and a correct fix fails its
own tests. `tests/conftest.py` refuses to start such a session, naming the
imported path, the expected path and this remedy (Plan 00358). A harness
worktree (`Agent(isolation: "worktree")`) arrives with no venv at all; run
`./scripts/setup_worktree.sh --here` in it rather than linking one: that builds
the venv of the worktree it is run in and creates no branch and no worktree.

## See Also (This Repo's Own Docs)

- Agent team workflow, lessons from the Wave 1 proof-of-concept, and
  copy-paste agent prompts: [CLAUDE/AgentTeam.md](AgentTeam.md)
- Reaping a TEAMMATE (`TaskStop`) is a separate act from reaping its worktree,
  and an unreaped idle teammate blocks `/goal`:
  [CLAUDE/AgentTeam.md](AgentTeam.md#reaping-teammates-taskstop)
- Self-install mode and the venv fingerprint layout:
  [CLAUDE/SELF_INSTALL.md](SELF_INSTALL.md)
- Plan workflow: [CLAUDE/PlanWorkflow.md](PlanWorkflow.md)
- Code lifecycle: [CLAUDE/CodeLifecycle/General.md](CodeLifecycle/General.md)
- Worktree setup script: `scripts/setup_worktree.sh`
- Worktree QA validation script: `scripts/validate_worktrees.sh`
