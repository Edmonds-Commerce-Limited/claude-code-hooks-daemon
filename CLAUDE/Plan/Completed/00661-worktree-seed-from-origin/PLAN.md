# Plan 00661: worktree seed from origin

**Status**: Complete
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
- [x] ✅ **Task 3.2**: Review r2 (`subagent-reports/261211-review-r2-opus.md`) approved; its release-note nit fixed (the warning is found in the daemon log, and stderr reaches only Claude Code's `--debug` log)
- [x] ✅ **Task 3.3**: CI QA fixes: the fetch timeout is `scaled_timeout(GIT_WORKTREE_SEED_FETCH, GIT_WORKTREE_SEED_BASE)`; the existence check uses `path_exists(unreadable_means=False)`; two test typing fixes. Budget arithmetic unchanged: the scaled fetch is capped at the 20 s seed-base ceiling and the surrounding `git_deadline` still bounds the whole step at `GIT_WORKTREE_SEED_BASE`, so the event (560 s) and init.sh wait (570 s) terms hold

### Accepted Nits

- A SIGKILL from the fetch timeout during the ref update can leave `refs/remotes/<r>/<d>.lock` behind, so later fetches fail and new worktrees stay on the last-fetched ref. The start point is still an origin commit (never unpushed local work), so only freshness suffers; `git fetch` reports the leftover lock to whoever runs it by hand.

## Success Criteria

- [x] `git log <remote>/<default>..<new branch>` is empty right after creation with an unpushed local commit on main
- [x] An offline fetch falls back to the last-fetched tracking ref (local HEAD only without one) and warns
- [x] `seed_from: head` keeps the old behaviour with no fetch
- [x] Lands on main with its own green CI run, shipping in v3.80.0; #655 commented and closed on landing
- [x] The event budget test still holds with the seed-base term
- [x] A release note exists in `CLAUDE/UPGRADES/UNRELEASED/release-notes/` (the pending-release holding area)
- [x] Targeted tests, black, ruff and mypy pass

## Delivery & Milestones

- Failing tests, then the fix, on branch `fix-655-seed-from-origin`.
