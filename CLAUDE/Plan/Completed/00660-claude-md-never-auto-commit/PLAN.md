# Plan 00660: the daemon never commits CLAUDE.md

**Status**: Complete
**Created**: 2026-12-11
**Owner**: dev
**Priority**: High
**GitHub Issue**: #648
**Recommended Executor**: Sonnet
**Execution Strategy**: Sub-Agent Orchestration
**Depends on**: Plan 00654 (`branches.mode: single-branch`). This branch is cut from `plan/single-branch-repo-mode`, and both land in the same post-release batch.

## Overview

A daemon restart that changes the generated `<hooksdaemon>` block commits CLAUDE.md, under the message "Auto: hooks daemon regenerated CLAUDE.md handler guidance", on whatever home branch the main checkout is on (`ClaudeMdInjector._auto_commit_if_dirty`). It bit four times on 11 December 2026:

- Local `main` ended one commit ahead of its remote with a commit nobody reviewed (a767edf3e).
- An earlier one (eb9ed6369) reached `origin/main` inside a later merge.
- Branches cut from such a `main` carry the stray commit, so merged work stops looking merged.

The code already refuses an off-home commit and skips a linked worktree. The defect is that any automatic commit exists at all.

**Decision: the daemon never commits CLAUDE.md.** It writes into the working tree, uncommitted, wherever that cannot strand the file on a branch that only accepts reviewed commits. The session commits it with its own work. A dedicated branch was rejected: it needs someone to merge it on every regeneration, and until they do, the block on the working branch stays stale, which is the problem `home_commit: false` already has.

| Where the main checkout is                               | At start-up                                                                                              | `regenerate-docs` (on request)  |
| -------------------------------------------------------- | -------------------------------------------------------------------------------------------------------- | ------------------------------- |
| A home branch, `branches.mode: feature-branch` (default) | Not written; a stale block is reported at SessionStart, naming `regenerate-docs` to run on a work branch | Refused, with the same guidance |
| A home branch, `branches.mode: single-branch`            | Written, uncommitted; SessionStart says to commit it                                                     | Written, uncommitted            |
| A work branch (not home)                                 | Written, uncommitted; SessionStart says to commit it with the work                                       | Written, uncommitted            |
| A linked worktree                                        | Left alone (unchanged)                                                                                   | Written, uncommitted            |
| Detached HEAD, or home unresolvable                      | Not written (fail safe)                                                                                  | Refused                         |

`branches.home_commit` stays a valid key so existing configs load, but it has no effect. Setting it logs a deprecation notice once per process.

Carry-over: an uncommitted CLAUDE.md follows a `git checkout`, so a block written on a work branch can arrive on home. The SessionStart notice judges where HEAD is now, not where the block was written: on a work branch (or a single-branch home) it says to commit it with the work; on a feature-mode home it says the block was carried from a work branch, must not be committed there, and should be committed on the work branch (never discarded: the file may hold the user's own edits); on a detached or unresolved HEAD it says not to commit it here. The notice is a state check on every call: it appears only when the working tree's block differs from the block in `HEAD:CLAUDE.md`. While CLAUDE.md is dirty, `git pull` can refuse if upstream touched it, and a `git checkout` to a branch whose CLAUDE.md differs is refused. Commit it on the work branch first. A hand edit that leaves the block equal to HEAD's never earns the notice. A detached HEAD in a linked worktree is refused (HEAD is judged before the worktree case).

## Goals

- No code path in the daemon creates a commit of CLAUDE.md.
- A single-branch-mode repository, where home is the work branch, still gets its block refreshed.
- A session is told when the block was written and left uncommitted, so it commits it rather than reverting it.

## Non-Goals

- Changing what the block contains, or the linked-worktree rule.
- Cleaning up the stray auto-commits already in history.
- Seeding new agent worktrees from `origin/<default>` rather than the main checkout's local HEAD. That path carried auto-commits and local pull merges into #639. It is a separate module (`handlers/worktree_create`), and it still matters once this plan has removed the auto-commit, so it is tracked as GitHub #655.

## Tasks

### Phase 1: TDD

- [x] ✅ **Task 1.1**: Failing tests for each row of the table, plus "no commit is ever made" on every path (assert the commit count and `HEAD` are unchanged).
- [x] ✅ **Task 1.2**: Remove `_auto_commit_if_dirty` and its commit plumbing. Rework `_run_inject`, `regenerate_refusal` and `block_not_refreshed_reason` to follow the table. Add the uncommitted-write notice.
- [x] ✅ **Task 1.3**: Deprecate `branches.home_commit` (config model docstring, a deprecation log, HANDLER_REFERENCE/CONFIGURATION docs, the `branch_sweep` message).
- [x] ✅ **Task 1.4**: Release note, and an upgrade note that the auto-commit is gone.

### Phase 2: Review and land

- [x] ✅ **Task 2.1**: Independent review; act on findings. Reports are in `subagent-reports/` (r1, r2, r3); r3 approves 2a6e2360e.
  - Review 261211-174822 (code-reviewer): fixed the uncommitted notice to follow HEAD now (work, single-branch home, carried onto feature-mode home, detached), set `_wrote_block` only when bytes changed, logged the `home_commit` deprecation once per process, updated the upgrade script text, judged detached HEAD before the linked-worktree case, added a controller-level notice test, and documented the checkout/pull consequence.
  - Re-review r2 (code-reviewer): the feature-mode notice advised `git restore CLAUDE.md`, which discards the user's own edits, and the sticky `_wrote_block` flag kept notifying after the block was committed. Fixed in Task 2.1: the notice never recommends a discard (it says to switch back with `git switch -` and commit on the work branch), and the flag is gone, replaced by a per-call comparison of the working-tree block with `HEAD:CLAUDE.md`'s.
- [x] ✅ **Task 2.2**: Comment the implementation on #648. Close it when the batch lands. Merged in #665
  (`b1980e792`); #648 closed with a summary. A live check followed: the main checkout's daemon restarted on main
  and made no commit (journal entry of 11 December 2026).

## Success Criteria

- [x] Each table row has a passing test, and no test path creates a commit.
- [x] Targeted QA (the injector, regenerate-docs, controller and branch_sweep tests, plus config surface) passes; batch CI runs the full suite. The targeted half passes (2164, then 1146 and 183 after the fixes); the full suite passed in #665's CI at `7d7afdc43`, arm64 included.
- [x] Independent review approves.
- [x] Release note written in `CLAUDE/UPGRADES/UNRELEASED/release-notes/` (the pending-release holding area).

## Delivery & Milestones

- Branch `fix-648-claude-md-never-auto-commit`, cut from `plan/single-branch-repo-mode` at 8d64abc1d.
