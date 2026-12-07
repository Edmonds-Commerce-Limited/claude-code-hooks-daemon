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
- [ ] 🔄 **Task 1.5**: An independent review of the design, then the owner's review in the hooks-daemon team's question 3 thread. The review's 13 findings are answered in DESIGN.md (second-round trials T9 to T16 in TRIALS.md); the owner's review is next.

### Phase 2: Dogfood in this repository

- [ ] ⬜ **Task 2.1**: Create the meta branch here and mount it. Make this plan (00649) the first plan kept on it, moved from the code tree.
- [ ] ⬜ **Task 2.2**: Build the commit link (the design's chosen mechanism) and the daemon verb that shows the plan state for a code commit. Make plan numbering, plan QA, the journal guard and the commit gates follow the mount. Everything switches on `plan_workflow.storage: meta_branch`, with a tree-mode regression test beside each changed path (DESIGN.md, Tree mode stays unchanged).
- [ ] ⬜ **Task 2.3**: Run real plan work on it across several seats and sub-agents, and record what breaks.

### Phase 3: Migrate

- [ ] ⬜ **Task 3.1**: Migrate every remaining plan in this repository to the meta branch, then turn the code tree's `CLAUDE/Plan` into the mount.
- [ ] ⬜ **Task 3.2**: An opt-in upgrade step that does the same migration for other repos that install the daemon.

## Success Criteria

- [ ] `DESIGN.md` covers every item in Goals, and each claim about git behaviour cites the scratch-repository trial that showed it.
- [ ] The owner has approved or changed the design, recorded in this plan.
- [ ] This plan lives on the meta branch of this repository, and a code commit shows its plan state through the daemon verb.
- [ ] Every plan in this repository is on the meta branch, and `CLAUDE/Plan` in the code tree is the mount.
- [ ] Shipped changes sit in the pending-release holding area (CLAUDE/UPGRADES/UNRELEASED/) until a release.

## Delivery & Milestones

- Owner chose the design-first option, then asked to dogfood it in this repository and plan the migration and the `CLAUDE/Plan` mount (hooks-daemon team, question 3).
