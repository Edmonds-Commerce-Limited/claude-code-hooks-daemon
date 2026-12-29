# Plan 00649: plans on a meta branch design

**Status**: In Progress
**Created**: 2026-12-04
**Owner**: dev
**Priority**: Medium
**Recommended Executor**: Opus
**Execution Strategy**: Sub-Agent Orchestration

## Overview

Plans, journals and niggles ledgers live in the code tree (`CLAUDE/Plan/`) today, so every work branch carries its own copy. Plan status, journals and ledger numbers drift between branches and clash at merge, and the same plan reads differently on different branches. The owner chose (hooks-daemon team, question 3) to design moving plans to a meta branch: one long-lived branch that holds only plans and journals and is never merged into the code.

What a move would lose is the link between a code change and its plan inside one commit. The owner asked for tooling that collects the plan commit's sha and records it with the code commit, and for any git mechanism that bridges that gap.

The owner then asked to dogfood it directly in this repository: create the meta branch here and make this plan the first one kept the new way. The existing plans are migrated afterwards. The code tree's `CLAUDE/Plan` becomes a symlink (or an equivalent mount) to the meta branch's checked-out folder, so the paths every tool and seat uses keep working.

## Goals

- A design document (`DESIGN.md` in this folder) that settles:

  - the layout of the meta branch;
  - how seats and sub-agents read and write it (a dedicated worktree, and concurrency between seats);
  - how plan numbering, plan QA, the journal guard, commit gates, the plan index and release notes follow it;
  - how a code commit is linked to the plan commit it implements;
  - the migration for this repo and for every repo that installs the daemon.

- A comparison of git mechanisms for the link, each tried in a scratch repository, not assumed:

  - a commit trailer (`Plan-Commit: <sha>`, written with `git interpret-trailers` by a commit-msg hook);
  - git notes on code commits (`refs/notes/plans`), including what it takes to push and fetch them;
  - a gitlink (a tree entry pinning a meta-branch commit, as a submodule does without a checkout), which records the exact plan state atomically with each code commit;
  - how each one survives a merge, a rebase, a cherry-pick and a squash, and how each reads back (`git log`, a daemon verb "show the plan state for this code commit").

- A recommendation with its trade-offs, for the owner to approve.

- How `CLAUDE/Plan` is mounted in every checkout: a symlink into a dedicated meta-branch worktree (or a better equivalent the trials find), how it is created for a fresh clone, every linked worktree and a sub-agent's worktree, and how git and the daemon's guards treat a symlinked directory.

- A migration plan for the existing plans (history kept, plan numbering unbroken, the code tree's copy removed in one step), and for other repos that install the daemon (opt-in, an upgrade step).

## Non-Goals

- Migrating the existing plans before the design is approved and the dogfood plan works.
- Changing what a plan holds or how plans are written.

## Tasks

### Phase 1: Design

- [x] ✅ **Task 1.1**: Inventory everything in the daemon that assumes plans sit in the code tree: handlers, CLI verbs, QA checks, tests, release tooling, documentation. See [INVENTORY.md](INVENTORY.md).
- [x] ✅ **Task 1.2**: Try each link mechanism in a scratch repository, through merge, rebase, cherry-pick, squash, push and fetch, and record what survives. See [TRIALS.md](TRIALS.md).
- [x] ✅ **Task 1.3**: Try the `CLAUDE/Plan` symlink-to-meta-worktree mount in a scratch repository: fresh clone, linked worktrees, sub-agent worktrees, `git status`, and the daemon's path guards. See [TRIALS.md](TRIALS.md).
- [x] ✅ **Task 1.4**: Write `DESIGN.md`: layout, mount, read and write path, concurrency, link mechanism, tooling changes, migration, rollback. See [DESIGN.md](DESIGN.md).
- [x] ✅ **Task 1.5**: Independent review of the design. Three rounds: 13 findings, then 6 in round 3, all answered in DESIGN.md (trials T9 to T17 in TRIALS.md). The owner's review followed: see Owner rulings.

### Phase 2: Hybrid dogfood in this repository (ready to start)

The smallest build that gets new plans living on `plans` here, losslessly (DESIGN.md, Lossless dogfood). Everything switches on `plan_workflow.storage: hybrid`, with a tree-mode regression test beside each changed path. No real plan is created on `plans` until Tasks 2.1 and 2.2 are both merged.

- [x] ✅ **Task 2.1**: Core. Run trial T18 first. Then: the `storage` config; `plans mount` (orphan branch by `commit-tree`, meta worktree, per-folder links, `info/exclude` lines, hooks); `plans commit` and `plans push` under one lock, with the out-of-tree merge; `mkplan.bash` creating new plans and journal entries on `plans`; plan numbering across both stores; `find-plan` searching both stores, labelled.
  - [x] T18 run and recorded in TRIALS.md (passed).
  - [x] `plan_workflow.storage` (`tree` default, `hybrid`; `meta_branch` accepted but refused by the verbs), `meta_branch`, `meta_worktree`.
  - [x] `plans mount`: orphan branch by `commit-tree` + `update-ref`, fetches an existing `origin/plans`, shared worktree, per-folder relative links computed per checkout, `info/exclude` lines, `post-checkout` hook (local, exits 0, chains an existing hook, left alone when the hooks directory is inside the work tree).
  - [x] `plans commit` and `plans push` under one `flock`; `push` merges out of tree (`merge-tree --write-tree`, `commit-tree`, `merge --ff-only`), reports conflicts with nothing changed, retries on rejection.
  - [x] `mkplan.bash` (template and deployed copy) creates plans and commits journal entries on `plans` when storage is hybrid; unchanged with storage `tree` or no daemon CLI.
  - [x] Plan numbering across both stores (`mkplan.bash` and the daemon's `next_plan_number_with_notice`); `find-plan` searches both, labelled in hybrid only.
  - Deferred to Task 2.2, none of it needed until storage is switched on: the commit gates' checks inside `commit`/`push` (so `plans commit` does not yet run the secret-word scan, conflict-marker, lint or plan QA checks); the raw-git deny in the meta worktree; the index re-sort after a merge and the niggle-number uniqueness check; the git older than 2.38 fallback (`push` fails fast with a clear message); journalling a plan that has been archived under `Completed/` on `plans`.
  - Deferred to Task 2.4: the `commit-msg` hook and trailers.
- [x] ✅ **Task 2.2**: Safety. The commit gates called by the verbs and the raw-git deny in the meta worktree (round-3 finding 1); plan QA on the meta side plus the tree-side skip of mounted folders, and the second allowed root in `contained_authored_path` (finding 3); `is_meta_worktree()` in every worktree-listing module that acts (finding 4); the realpath mapping in `ProjectLayout`, the two guard exemptions, and the stop-guard meta check.
  - [x] `plans commit` runs the sensitive-content, conflict-marker, staged-lint and plan QA checks (`plans_gates.py`).
  - [x] Raw `git commit`/`merge`/`push` denied inside the meta worktree (`R-GIT-META-WORKTREE-RAW`).
  - [x] Plan QA on the meta side; the tree side skips mounted folders; `contained_authored_path` allows the meta worktree as a second root.
  - [x] `is_meta_worktree()` in the worktree listing (reap, judge, prune, evacuate, seed, remove); the `plans` branch exempt from branch sweeps, the release slate and delete proofs.
  - [x] `ProjectLayout` realpath mapping; `subagent_worktree_write_guard` and `project_containment` exemptions; the stop guard flags uncommitted plan work in the meta worktree.
  - [x] `_meta_branch_highest` takes the loaded config; config-changes manifest for `plan_workflow.storage`.
  - [x] `plans push` scans the outgoing commits for sensitive content and conflict markers, and refuses when the scan cannot run.
  - [x] The git older than 2.38 fallback (`push` fails fast) has a test.
  - [x] The stop guard also flags unpushed commits on `plans` (advisory, when a remote exists).
  - [x] Carried from Task 2.1 (branch `plan-00649-build`):
    - Niggle-number uniqueness: the plan QA check `niggle-number-unique`, per ledger. The seeded `.gitattributes` also unions each ledger's `STATUS-INDEX.md` and `NIGGLES.md`.
    - Journalling a plan archived under `Completed/` on `plans`: `mkplan.bash --journal` falls back to the meta worktree.
    - The index re-sort is dropped, an engineering call. No plan QA check enforces row order, and index sections are ordered by hand (a priority order), which a number sort would destroy. The duplicates a union could leave are caught by `row-folder-bijection` and `no-new-collisions`.
  - [x] Three defects found while building those, fixed on the same branch. Each would have refused the first real plan in a project that runs the plan QA gate in block mode, as this repository does:
    - Meta-side plan QA judged an empty tree: the tree-side skip of mounted folders also skipped the meta worktree's own folders.
    - Commit-scoped checks never matched a meta-side staged path, which has no prefix (`CheckContext.plan_dir_prefix`).
    - The seeded `plans` index used a table, which plan QA does not read as rows, and it had no `Completed/` archive. The index now uses the row grammar, `Completed/README.md` is seeded, and `mkplan.bash` writes the new plan's row (`plans index-add`) into its create commit.
- [ ] ⬜ **Task 2.3**: Switch this repository on: `storage: hybrid`, `plans mount`, the pointer line in `CLAUDE/Plan/README.md`, push `plans`, and confirm `gh run list --branch plans` stays empty.
  - [x] Unmounted hybrid checkout (config says hybrid, `plans mount` never run, which every other seat is the moment this merges) made safe, each with a test ([decision](JOURNAL/2026-12-12/024642Z-decision-d64c71.md)): `mkplan.bash --journal` mounts on demand; a hybrid config with no daemon CLI refuses instead of writing a plan into the tree; `plans commit`/`push`/`index-add`/`index-check` refuse naming `plans mount` (`index-add` used to raise a traceback); SessionStart advises `plans mount`. `mkplan.bash` create, `find-plan`, numbering, `plans state`, plan QA and the stop guard already behaved.
  - [ ] `plan_workflow.storage: hybrid` in `.claude/hooks-daemon.yaml`. Set and validated on this branch, then put back to `tree` before merge (coordinator ruling, 2026-12-19): the merge must not switch storage on, because switching on needs Phase 5 first. It is set again at Task 5.7.
  - [ ] The pointer line in `CLAUDE/Plan/README.md`. Written, then taken out with the storage flip; restored at Task 5.6.
  - [x] `tests/integration/test_ci_ignores_plans_branch.py`: no workflow's `push` trigger matches `plans` (the structural half of the empty `gh run list`).
  - [x] Review r5 ([report](subagent-reports/261212-review-r5-2-3-prep.md)) approved; its findings taken: a tree plan is journalled with no CLI (the plans store is consulted only when the tree scan finds nothing or a link); the advice is a runnable launcher command with `--project-root`, and the commit-msg snippet is the launcher loop, tested by running it; one config source, the main checkout's, for `mkplan.bash`, `load_plans_meta`, numbering, `find-plan` and the pre-push guard, tested from a linked worktree whose branch has an older config; the CI test also checks `create`/`delete`, `pull_request`/`pull_request_target` and GitHub's filter globs (`!`, `*`, `**`, `?`, `+`, `[...]`), failing closed on a pattern it cannot read; the `manual` message names its reason (a `commit-msg.local`, or a hooks path this clone does not own); the SessionStart advisory uses the same mounted check as the verbs.
  - [x] Review r6 ([report](subagent-reports/261212-review-r6-r5-fixes.md)) approved the r5 fixes; its four findings taken: the main-checkout rule is written up in DESIGN.md with a SessionStart advisory for a worktree that says hybrid under a tree main checkout; `find-plan` takes the plan directory from the same config and reports an invalid one without a traceback; `_manual_reason` shares `_hooks_directory` with `_install_hook`; tests for an invalid main config, a bare clone and a separate git directory, and `find-plan` and the pre-push guard from a linked worktree.
  - [ ] ⬜ Live steps, only after this branch is on main: pull main in the main checkout first (storage follows its config), run `bin/hooks-daemon plans mount` in the real checkout, then push `plans` IMMEDIATELY, before any other seat pulls the merge, and confirm `gh run list --branch plans` is empty. Why first: two seats that mount before `plans` exists on origin make the same root commit and merge cleanly, but each takes its next plan number from what it can see, so two seats can take the same number in that window. Do not run `mkplan.bash` in a checkout before the merge. Do not tick Task 2.3 before this.
- [x] ✅ **Task 2.4**: The commit link: `commit-msg` trailers with the stale `Plan-Commit` warning, the push-reachability check, and `plan-state`.
  - [x] `plans_link.py`: `stamp_message` (the trailers, kept on restamp; the stale warning) and `plan_state` (top level, `Completed/` or `Cancelled/`; the plans commits since the parent's stamp).
  - [x] `plans mount` installs a chaining `commit-msg` hook beside `post-checkout`; verbs `plans stamp <file> [--if-enabled]` and `plans state <commit> [NNNNN]`.
  - [x] Reachability lives in the existing git `pre-push` hook, not a PreToolUse check: it runs `plans push` first and never refuses the code push, so it adds no gate.
  - [x] A hooks directory inside the work tree (`manual`) leaves commits unstamped: `plans mount` now says so on stderr, even under `--quiet`. Chosen because `mkplan.bash` mounts quietly on every plan creation, so agents see it where they work; advisory only, no block.
  - [x] Independent review r1 ([report](subagent-reports/261211-review-r1-tasks-2-2-2-4-opus.md)): both bugs and three of the five risks fixed (an aborted commit is never stamped; the landing verdict precedes publishing; one `git log` per pushed ref; the hook runs in tests; a restamp keeps the first link).
  - [x] r1 risk 3: `mount` upgrades a v3.79.0-seeded branch with one fixed-identity commit; the root seed stays the v3.79.0 one, so every clone shares root and upgrade. A table holding rows, or an uncommitted seed edit, is reported (`manual`) and never rewritten.
  - [x] Review r2 of the upgrade ([report](subagent-reports/261211-review-r2-seed-upgrade-opus.md)): the upgrade decides from `HEAD`, so an interrupted one is finished by the next mount, and a failed upgrade commit is reported, not raised; `plans index-check` lets `mkplan.bash` refuse an index it cannot add to before it takes a number. Open from r2: no test merges two clones that upgraded on different parents (the reviewer's probe converged).
  - [x] Review r3 ([report](subagent-reports/261211-review-r3-r2-fixes-opus.md)) approved the r2 fixes; its findings A (a pending upgrade riding into a plan commit) and B (a staged seed edit) are fixed. Open from r3: CRLF and a transient `git show` failure are read loosely (C).
  - [x] r1 nit: a refused `plans commit` in `mkplan.bash` names the one command that commits the folder and its row together.
  - Kept as is (r1 nit): the body fallback matches a `Plan-Commit:` line anywhere in the message, because it exists for squash messages, where the line is not in the last paragraph.
  - [x] r1 risk 6 (N954): the second N621 write-up is renumbered N956, and `niggle-number-unique` now also reads `### N<n> —` write-up headings; `### N<n> reopened —` keeps its number. All 16 ledgers (820 headings) were scanned: no other duplicate.
  - [x] Review r4 ([report](subagent-reports/261211-review-r4-n954-delta-opus.md)) approved; both findings taken: a git failure checking that a seed file exists now raises, and a duplicate heading is caught with any common separator or heading level (ranges excluded).
  - [x] r2 suggestion 4: a test merges two clones that upgraded on different parents; one seed results. r3 C, in part: a failing `git show` of `HEAD` raises instead of reading as a missing file; CRLF stays read loosely (the daemon writes LF).
- [ ] ⬜ **Task 2.5**: Run real new plans on it across several seats and sub-agents, and record what breaks.

### Phase 3: Migrate existing plans (deferred; needs the owner's go-ahead)

- [ ] ⬜ **Task 3.1**: Move every existing plan in this repository to `plans` (`storage: meta_branch`, the whole-directory mount, `plans carry`, the plan-path gate), only when the owner asks after the hybrid dogfood.
- [ ] ⬜ **Task 3.2**: An opt-in upgrade step for other repos that install the daemon (hybrid or full).

### Phase 4: Daemon config and metadata on the meta branch (planned; design reviewed later)

Owner request via lts-ops, 2026-12-19, relayed by the coordinator. The daemon's own configuration and metadata live on the `plans` meta branch, beside the plans, and are read the same whatever branch the code checkout has out.

- [ ] ⬜ **Task 4.1**: Design: which config and which metadata move (daemon config; the branch ledger; park and keep records), how a checkout on any branch reads them through the meta worktree, and how a write reaches them under the `plans` lock. Written into DESIGN.md. The branch-ledger move must also fold in each checkout's `untracked/branch-removals.pending.jsonl` side-file (GitHub #846: the daemon's appends while the ledger is tracked, same record format, deduplicated by record).
- [ ] ⬜ **Task 4.2**: Independent review of the Task 4.1 design before any code.
- [ ] ⬜ **Task 4.3**: Build behind the same reversible switch and losslessness check as the rollout stages (Phase 5); it ships through those stages, never ahead of them.

### Phase 5: Proven, then used (order set 2026-12-29)

The parts of this plan that shipped are dormant while `plan_workflow.storage` is `tree`. They go into use only when each has been proven, in this order. Each part is a pull request of its own, switched off. No real plan goes onto the `plans` branch before Task 5.1 and point 1 of Task 5.3 are done. No release calls the feature ready before Task 5.8 has passed; until then the notes of any release say in one line that it is not.

- [ ] ⬜ **Task 5.1**: `plans check`, a daemon verb run before and after a switch: a snapshot of every plan (number, folder, store, path, hash and execute bit of each file, target of each link), and a comparison that names each plan that is missing, newly there twice, or changed. A move between the stores or into an archive is reported as a move. Doubles that stood there before are listed apart. Files git ignores are named as not carried.
- [ ] ⬜ **Task 5.2**: `plans back`, the way back as a command: every plan on `plans` is written into the code tree, the check of Task 5.1 runs inside it, and it stops when a plan would be missing. Rows too for a seat that still holds plans it has not pushed when another seat switches back: its next session start says so. Tried first in a throw-away repository, then in real use.
- [ ] ⬜ **Task 5.3**: Three faults, a failing row each before anything is built:
  - [ ] The same number taken twice, at any time and offline (GitHub #1267): two clones, one remote, both fetch, both create, both push. The later one gets a new number (folder, index row, title, links, its own counter), or its push is refused naming both plans and the one command that renumbers.
  - [ ] A conflict in `plans push` has no way out (GitHub #1268): a way to settle it that records both parents and never leaves the shared worktree in the middle of a merge.
  - [ ] Two histories without a common start: a verb that carries the local plans over, or a text that names only steps the guards allow.
- [ ] ⬜ **Task 5.4**: The move of the old plans (`plans carry`, `storage: meta_branch`) with the gate on plan paths (GitHub #1269), built and tried in a throw-away repository. The run on this repository's real plans is Task 3.1, a unit of its own, with the output of the check before and after attached.
- [ ] ⬜ **Task 5.5**: The guide: switching on, daily use, a conflict, going back. Tested by following it word for word in a fresh clone.
- [ ] ⬜ **Task 5.6**: The pointer line in `CLAUDE/Plan/README.md`, and the push order: `plans` is pushed before the code commit that names it.
- [ ] ⬜ **Task 5.7**: Switch this repository on (Task 2.3's live steps), with the check before and after.
- [ ] ⬜ **Task 5.8**: Real use across several seats (Task 2.5) for a soak period the reviewer sets. It has passed only when the reviewer says so in writing.
- [ ] ⬜ **Task 5.9**: A pilot in one client repository, then the others one at a time, each with the switch and the check before and after. The next starts only when the check of the one before has passed.

What is dormant today, and what proves it:

- Mounting, creating, committing and pushing plans on `plans` (Tasks 2.1, 2.2): Tasks 5.1, 5.3 and 5.7.
- Numbers across both stores (Task 2.1): Task 5.3, first point.
- The merge inside `plans push` (Task 2.1): Task 5.3, second and third point.
- The trailers and `plans state` (Task 2.4): Task 5.6.
- Going back to `tree`: Task 5.2.

## Success Criteria

- [ ] `DESIGN.md` covers every item in Goals, and each claim about git behaviour cites the scratch-repository trial that showed it.
- [x] The owner has approved or changed the design, recorded in this plan.
- [ ] New plans in this repository are created and kept on the `plans` branch, existing plans stay untouched on `main`, `find-plan` finds both, and a code commit shows its plan state through the daemon verb.
- [ ] Moving the existing plans is decided by the owner after the hybrid dogfood (Phase 3).
- [ ] Shipped changes sit in the pending-release holding area (CLAUDE/UPGRADES/UNRELEASED/) until a release.

## Delivery & Milestones

- Owner chose the design-first option, then asked to dogfood it in this repository and plan the migration and the `CLAUDE/Plan` mount (hooks-daemon team, question 3).

## Owner rulings

- **2026-12-08**, teamchat, hooks-daemon questions room, about this plan: "YES get it done". Under that instruction owner questions 1 to 6 and 8 in DESIGN.md are settled as their recommended answers; the owner may overrule any of them. Question 7 (a GitHub server-side rule on `plans`) stays open as a repository-admin step for the owner.
- **2026-12-08 11:44Z**, same room: "i want this planning branch stuff up and runnign adn actively dog fooded in this repo as well - ASAP . Keep it lossless for now - (i.e dont delete the planning in the main branch) start using hte new system for new plans and lets see how it goes." Phase 2 is therefore the hybrid build (new plans on `plans`, existing plans untouched on `main`), and moving existing plans is deferred to Phase 3.
- **2026-12-19 14:18Z**, relayed verbatim by the coordinator: "this needs rolling out carefully to ensure its robust, but I really think it can make a huge difference and solve some major problems". Hence Phase 5: three stages, each with a reversible switch and a before/after losslessness check. Also the same day, via lts-ops: daemon config and daemon metadata on the meta branch (Phase 4).
- Engineering calls by the coordinator on round-3 findings 5 and 6: the orphan branch is created with `git commit-tree` and `git update-ref` (no minimum git version), and a stale `Plan-Commit` gets a warning from the `commit-msg` hook, never a block.
