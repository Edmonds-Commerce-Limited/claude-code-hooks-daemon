# Plan 00655: merge commit only landings

**Status**: Complete
**Created**: 2026-12-10
**Owner**: dev
**Priority**: High
**Recommended Executor**: Opus
**Execution Strategy**: Sub-Agent Orchestration
**GitHub Issue**: #629

## Overview

Owner rule (hooks-daemon Q104 and lts-ops Q83): work lands on a default branch only by merge commit. Squash merges, rebase merges, fast-forward-only landings, cherry-pick landings, required linear history and force pushes are all banned. Direct commits to the default branch are allowed only per repository with the owner's approval, and plan and journal commits stay allowed until Plan 00649 (plans on their own branch) ships.

The daemon was the source of the opposite advice: its own process docs told every client to "fast-forward main to the tested sha". This plan rewrites that guidance, then builds guards that enforce the rule by default in every project that installs the daemon.

## Goals

- The daemon's landing guidance says merge commit (`git merge --no-ff`) everywhere, and its advice never suggests cherry-pick, rebase or squash to bring work back.
- Guards, on by default: every squash route blocked with no escape hatch; `--ff-only` into the default branch blocked; a push adding non-merge commits to the default branch refused, except plan-only commits and repositories with the owner-approved direct-commit setting.
- A docs QA check that fails on shipped fast-forward or linear-history landing guidance.
- This repository's GitHub settings match the rule.

## Non-Goals

- Other teams' repositories: each team's coordinator rolls the rule out there (lts-ops tracks the estate).
- Branch removal proofs: issue #628.

## Tasks

### Phase 1: Guidance and settings

- [x] ✅ **Task 1.1**: Repository settings: merge commits only, squash and rebase off; `main` protected against force pushes and deletion, linear history not required.
- [x] ✅ **Task 1.2**: Rewrite the landing docs (AgentTeam, QA, Worktree, IssueSdlc), the `llm_qa.py main-moved` landing step and the cherry-pick advice (PR #633).

### Phase 2: Enforcement

- [x] ✅ **Task 2.1**: Block every squash route and remove `MUST_SQUASH_BECAUSE`.
- [x] ✅ **Task 2.2**: Block `--ff-only` into the default branch.
- [x] ✅ **Task 2.3**: Refuse a push adding non-merge commits to the default branch, with the plan-only exemption and the per-repository direct-commit setting (off by default).
- [x] ✅ **Task 2.4**: Docs QA check against fast-forward and linear-history landing guidance.
- [x] ✅ **Task 2.5**: Independent review of Phase 2, then merge. The review (`subagent-reports/261210-guards-review-opus.md`) asked for changes; the fixes landed in PR #634 and the no-op rebase fix in PR #635.
- [x] ✅ **Task 2.6**: Check pushes at push time too: a git `pre-push` hook, on by default and chained to any project hook, sharing the push guard's reading. Installed by the daemon's deferred start-up and by `hooks-daemon repair`; it fails open with a stderr warning when the daemon cannot run.
- [x] ✅ **Task 2.7**: Detect re-landed topics by patch-id at push time (links #628's patch-equivalence work). Rule `R-GIT-PUSH-RELANDED-TOPIC`; notes in `subagent-reports/261210-reland-patch-id-opus.md`.

## Success Criteria

- [x] No shipped doc or advice recommends a fast-forward, rebase, cherry-pick or squash landing.
- [x] Each guard is on by default, with unit and acceptance tests.
- [x] A release-notes callout for each user-visible change sits in the pending-release holding area (`CLAUDE/UPGRADES/UNRELEASED/release-notes/`).

## Delivery & Milestones

- Phase 1 guidance: PR #633, merge `e855dcd9b`.
- Phase 2 enforcement and pre-push hook (Tasks 2.1-2.6): PR #634, merge `a24c93147`; no-op rebase fix: PR #635, merge `bfacf971f`.
- Re-landed topic detection (Task 2.7): PR #636, merge `7eff0f24a`.
- Release-notes callouts: `CLAUDE/UPGRADES/UNRELEASED/release-notes/001-landings-are-merge-commits.md` and `002-merge-commit-landings-enforced.md`.
