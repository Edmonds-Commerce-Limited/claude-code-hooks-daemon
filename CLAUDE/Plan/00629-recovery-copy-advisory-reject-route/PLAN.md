# Plan 00629: recovery copy advisory reject route

**Status**: Not Started
**Created**: 2026-11-21
**Owner**: joseph
**Priority**: Medium
**Recommended Executor**: Opus
**Execution Strategy**: Sub-Agent Orchestration

## Overview

Revision 2. [PLAN-v1.md](PLAN-v1.md) pointed the advice at the reject route's
recovery bundle; the owner ruled out bundles on 2026-12-08 ("no bundle saving -
this is just sprawl by another name"), and Plan 00637 Phase 4 removes them
(see [CRITIQUE-v1.md](CRITIQUE-v1.md)).

`recovery_copy_advisory` (`src/claude_code_hooks_daemon/core/branch_practice.py`, surfaced by
`branch_creation_guard` on a recovery-shaped branch name) still tells agents to keep a recovery
copy as `git update-ref refs/archive/<name> <sha>`. The owner rejected archive refs because they
sprawl and hide valuable work (00620 Overview). This plan replaces that advice: no recovery copy
is kept. Work with value is completed and merged; work with no value leaves through the
three-vote route of Plan 00637 Phase 4, whose record is the ledger and the daily report line.

This changes advice only. It must not loosen any guard: the advisory never blocks today, and the
`remote-held` tier and the remote archive proof stay as they are (RULINGS Q6).

## Goals

- `recovery_copy_advisory` no longer advises `refs/archive/<name>` and names no bundle. It tells
  the agent a recovery-copy branch is not needed: valuable work is completed and merged (a park
  is a bounded pause; a real hold-up is BLOCKED with its blocker), and worthless work goes to
  `branch-reject request`.
- The branch-practice docs say the same, in the template and the deployed copy.

## Non-Goals

- No change to delete behaviour, the reject route, the `remote-held` tier or the remote archive
  proof (`utils/remote_refs.py`, `tests/unit/core/test_remote_archive_proof.py`), which still
  recognise existing `refs/archive/` refs on a remote. The route itself changes in Plan 00637.
- No change to `RECOVERY_COPY_PATTERNS` or to when the advisory fires.
- Plan 00619 is not reopened.

## Tasks

### Phase 1: Advice and docs

- [ ] ⬜ **Task 1.1**: Red tests first. Update `tests/unit/core/test_branch_practice.py` (the
  assertion that the advice names `refs/archive/`) and
  `tests/unit/handlers/pre_tool_use/test_branch_creation_guard.py` (lines asserting
  `refs/archive/rescue/plan-9` and the guidance text) to require the complete-or-vote wording
  and the absence of `refs/archive/` and of any bundle.
- [ ] ⬜ **Task 1.2**: Change `recovery_copy_advisory`, the module docstring of
  `core/branch_practice.py`, the `constants/branch_guard.py` comment and the
  `branch_creation_guard` guidance string. Print the commands through the existing
  docs-command helper so the wrapper path is right in a client install.
- [ ] ⬜ **Task 1.3**: Update the "Branch Practice" section of
  `src/claude_code_hooks_daemon/install/templates/core/Worktree.core.md` and redeploy
  `CLAUDE/core/Worktree.core.md`; regenerate the handler guidance if it changes.
- [ ] ⬜ **Task 1.4**: Release note in `CLAUDE/UPGRADES/UNRELEASED/release-notes/`.

### Phase 2: Close

- [ ] ⬜ **Task 2.1**: Targeted QA, independent review confirming no guard was loosened,
  merge.

## Dependencies

- Plan 00637 Phase 4 (three-vote route, bundles removed) lands first, so the advice names a
  route that exists.

## Success Criteria

- [ ] `recovery_copy_advisory` never names `refs/archive/` or a bundle, and names the
  complete-or-vote routes (pinned by `tests/unit/core/test_branch_practice.py`).
- [ ] `branch_creation_guard` guidance and the deployed branch practice agree with it.
- [ ] No guard verdict changes (the branch creation guard, delete and remote archive proof
  tests pass unchanged apart from the advice text).
- [ ] A release note records the change in the pending-release holding area
  (CLAUDE/UPGRADES/UNRELEASED/release-notes/).

## Delivery & Milestones

- Plan filed by Plan 00620 Task 3.1 after 00620 merged to main (merge commit 69e375788).
- Revised (v2) after the owner's 2026-12-08 no-bundle ruling (Plan 00637 Phase 4).
