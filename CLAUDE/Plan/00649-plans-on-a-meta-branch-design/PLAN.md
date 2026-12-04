# Plan 00649: plans on a meta branch design

**Status**: Not Started
**Created**: 2026-12-04
**Owner**: dev
**Priority**: Medium
**Recommended Executor**: Opus
**Execution Strategy**: Sub-Agent Orchestration

## Overview

Plans, journals and niggles ledgers live in the code tree (`CLAUDE/Plan/`) today, so every work branch carries its own copy. Plan status, journals and ledger numbers drift between branches and clash at merge, and the same plan reads differently on different branches. The owner chose (hooks-daemon team, question 3) to design moving plans to a meta branch: one long-lived branch that holds only plans and journals and is never merged into the code.

What a move would lose is the link between a code change and its plan inside one commit. The owner asked for tooling that collects the plan commit's sha and records it with the code commit, and for any git mechanism that bridges that gap.

This plan is the design only. Building it is a later plan, after the owner reviews the design.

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

## Non-Goals

- Building the meta branch or moving any plan. That waits for the approved design.
- Changing what a plan holds or how plans are written.

## Tasks

### Phase 1: Design

- [ ] ⬜ **Task 1.1**: Inventory everything in the daemon that assumes plans sit in the code tree: handlers, CLI verbs, QA checks, tests, release tooling, documentation.
- [ ] ⬜ **Task 1.2**: Try each link mechanism in a scratch repository, through merge, rebase, cherry-pick, squash, push and fetch, and record what survives.
- [ ] ⬜ **Task 1.3**: Write `DESIGN.md`: layout, read and write path, concurrency, link mechanism, tooling changes, migration, rollback.
- [ ] ⬜ **Task 1.4**: An independent review of the design, then the owner's review in the hooks-daemon team's question 3 thread.

## Success Criteria

- [ ] `DESIGN.md` covers every item in Goals, and each claim about git behaviour cites the scratch-repository trial that showed it.
- [ ] The owner has approved or changed the design, recorded in this plan.
- [ ] Any shipped change sits in the pending-release holding area (CLAUDE/UPGRADES/UNRELEASED/) until a release; this design plan itself ships none.

## Delivery & Milestones

- Owner chose the design-first option (hooks-daemon team, question 3).
