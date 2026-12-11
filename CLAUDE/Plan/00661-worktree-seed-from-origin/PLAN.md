# Plan 00661: worktree seed from origin

**Status**: In Progress
**Created**: 2026-12-11
**Owner**: dev
**Priority**: Medium
**Recommended Executor**: Sonnet
**Execution Strategy**: Sub-Agent Orchestration
**GitHub Issue**: #655

## Overview

The WorktreeCreate handler runs `git worktree add -b <branch> <path>` with no start
point, so a new worktree branch starts at the main checkout's local HEAD. Any unpushed
local commit or local pull merge rides into the next pull request (#639 carried four).

The handler now seeds the branch from `<remote>/<default>`, freshly fetched, and falls back
to local HEAD only when that cannot be done (offline fetch, no remote, unresolvable
default), with a warning in the result guidance and the log that names the fallback and why.

## Goals

- A new worktree branch holds no commit that `<remote>/<default>` lacks.
- The default branch and remote come from `branches.default` / `branches.remote`, never a hardcoded name.
- The fetch is bounded and fits the WorktreeCreate event budget.

## Non-Goals

- Supporting an explicit base in the hook input: the event carries only a name, so there is none to keep.
- Changing how a worktree is seeded with files.

## Tasks

### Phase 1: Failing tests

- [x] ✅ **Task 1.1**: Real-repo tests with a bare origin: unpushed local commit not inherited, origin ahead is used, origin behind local still uses origin
- [x] ✅ **Task 1.2**: Fallback tests: no remote, fetch fails, default unresolvable, each warns

### Phase 2: Fix

- [x] ✅ **Task 2.1**: Seed-base timeout constants and event budget term in `constants/timeout.py`
- [x] ✅ **Task 2.2**: Resolve default and remote, fetch, pass the start point and `--no-track` to `git worktree add`
- [x] ✅ **Task 2.3**: Warning in guidance and log on every fallback
- [x] ✅ **Task 2.4**: Release note 010

### Phase 3: Review r1 (`subagent-reports/261211-review-r1-opus.md`)

- [x] ✅ **Task 3.1**: Review r1 fixes: a failed fetch seeds from the last-fetched tracking ref (local HEAD only without one); the warning travels as `systemMessage` and the forwarder prints it on stderr (no SubagentStart channel exists); `seed_from: remote | head` option; release note 010 corrected with its own behaviour-change callout

## Success Criteria

- [x] `git log <remote>/<default>..<new branch>` is empty right after creation with an unpushed local commit on main
- [x] An offline fetch falls back to local HEAD and warns
- [x] The event budget test still holds with the seed-base term
- [x] A release note exists in `CLAUDE/UPGRADES/UNRELEASED/release-notes/` (the pending-release holding area)
- [x] Targeted tests, black, ruff and mypy pass

## Delivery & Milestones

- Failing tests, then the fix, on branch `fix-655-seed-from-origin`.
