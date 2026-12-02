# Plan 00643: coordinator relayed human release approval

**Status**: Not Started
**Created**: 2026-12-02
**Owner**: dev
**Priority**: High
**Recommended Executor**: Opus
**Execution Strategy**: Sub-Agent Orchestration

## Overview

Owner request: "we need to set things up so that the coordinator can approve
releases directly without needing me to manually join this session". The
owner then ruled (Q25, verified human event
`$RKEjfTxHtEhp6HReahVIAuEd8wTxzEOEoPIhmUbuTOc`): the coordinator calls minor
and patch releases; a major stays human-only; the daemon's own QA, CI and
review are the quality gate, and the release is a lifecycle trigger.

**Design revision 4** ([DESIGN.md](DESIGN.md)): a minor or patch release
starts when the releasing session cites a `RELEASE CALL` line the team's
coordinator posted in the questions room, verified on the homeserver
(sender's role from the verified roster, never from the text). The DAEMON,
not the agent, verifies the call and creates the release state file and an
audit record. Single use per version across worktrees, bounded window,
version class derived from tags on `origin`. Tag and publish are
deny-by-default verbs, re-verified against the homeserver and the remote. A
human typing `/release` keeps working unchanged. Revisions 1-3 (a cited
human approval) are in [DESIGN-v3.md](DESIGN-v3.md); both reviews are in the
JOURNAL.

**Design only.** Code is dispatched after a third independent review, in the
phase order below (Phase 1 needs no teamchat contract).

## Goals

- A verified coordinator can call a minor or patch release with no human
  message; nothing else can (worker seat, sub-agent, file write, forged
  envelope, replay).
- A major release stays human-only.
- No agent creates the release state file or the authorisation records.
- The authorising event id is recorded for audit.

## Non-Goals

- Making the human the safety net for minor and patch releases.
- Using a role as authority for anything except starting a minor or patch
  release (DESIGN.md section 1, amended invariants).
- Changing the release pipeline's blocking gates.

## Tasks

### Phase 0: Prerequisites

- [ ] ⬜ **Task 0.1**: Confirm the teamchat contract the call needs: `verify`
  answers a SEAT's questions-room line with its `text`, and the sender's
  role comes from a homeserver-held roster no agent seat can write (shared
  with Plan 00634 Task 2.4). If not available, Phase 2 is not built.
- [ ] ⬜ **Task 0.2**: Amend the wording of Plan 00631's role-gate invariant
  and Plan 00634's "role as approval" non-goal to name this one exception.
- [ ] ⬜ **Task 0.3**: Independent security review round 3 of DESIGN.md
  revision 4; report under `subagent-reports/`.
- [ ] ⬜ **Task 0.4**: Close each `.claude/init.sh` fail-open forwarder state
  an agent can induce (R14). The call route cannot be enabled until done.
- [ ] ⬜ **Task 0.5**: DEPENDENCY (coordinator's separate PR in progress): the
  human-prompt classifier accepts a human-typed slash command and rejects a
  Skill-tool one. The human route is gated only after it lands.

### Phase 1: Implementable first (no teamchat contract)

- [ ] ⬜ **Task 1.1**: `release_outward_gate`: deny-by-default tag/publish
  verb classifier, interpreters included; a verb with no release in flight
  is denied (tests first, DESIGN.md section 13 verb suite).
- [ ] ⬜ **Task 1.2**: Common-dir records and ledger under `fcntl.flock`
  (`releases/<X.Y.Z>.json`); single use per version; `release-start --abort`.
- [ ] ⬜ **Task 1.3**: `bin/hooks-daemon release-start` (daemon-side create)
  and `release_state_gate` (agents may not create the state file or
  records; progress-only edits; `rm` allowed).
- [ ] ⬜ **Task 1.4**: Version class from `origin` tags (patch or minor);
  version freeness on `origin` and GitHub releases.
- [ ] ⬜ **Task 1.5**: Tagged-commit check: first parent is the recorded
  `origin_main_sha`; diff only release files.
- [ ] ⬜ **Task 1.6**: Deny `hooks-daemon stop` and daemon kills while a
  release is in flight in any worktree.
- [ ] ⬜ **Task 1.7**: Human route through `release-start --human`, hook
  input's own transcript scanned whole (records only until Task 0.5 lands,
  then gates).

### Phase 2: The coordinator call (after Task 0.1)

- [ ] ⬜ **Task 2.1**: `utils/release_call.py`: DESIGN.md section 3 checks,
  each refusal tested first, with forgery, replay and relay-text suites.
- [ ] ⬜ **Task 2.2**: `release-start --call`; config `release_call.enabled`
  (off; refused until Task 0.4), `window_seconds`.
- [ ] ⬜ **Task 2.3**: Tag, publish and release-PR-merge re-verification of
  the call against the homeserver.
- [ ] ⬜ **Task 2.4**: `invoke.sh` `team=`/`call=` parsing; SKILL.md usage;
  RELEASING.md "A RELEASE IS HUMAN-GATED" rewritten for the two routes, the
  state file's `authorisation` block, and the section 9 table.

### Phase 3: Optional hardening

- [ ] ⬜ **Task 3.1**: GitHub `v*` tag ruleset and `release-assets`
  environment protection, written as code in the repo (settings as IaC).
- [ ] ⬜ **Task 3.2**: `write_protected_paths` for the config, these
  handlers and `.claude/init.sh`.

### Phase 4: Ship

- [ ] ⬜ **Task 4.1**: Targeted QA per phase; full gate via the coordinator.
- [ ] ⬜ **Task 4.2**: Release note and config-changes manifest in
  `CLAUDE/UPGRADES/UNRELEASED/`.

## Owner decisions

Settled (Q25): the coordinator may call minor and patch releases; a major is
human-only.

Open:

- **O-H**: may the coordinator call a `hotfix` (patch, fast path)? Proposed:
  yes.
- **O-W**: may the coordinator call `accept-wip` (release over in-flight
  work)? Proposed: no; the slate gate protects in-flight work, so it stays
  human.
- **O-C**: must the caller be the team's DECLARED coordinator only, or any
  seat with duty coordinator? Proposed: declared coordinator only.
- **O3**: the call's window. Proposed: 4 hours.
- **O7** (optional): adopt the GitHub tag ruleset and environment protection
  as code (Task 3.1)?

## Dependencies

- Plan 00634 (verify runner, cite grammar, refusal style; its Task 2.4 live
  check), Plan 00631 (seat, team and role probe), the coordinator's
  classifier fix (Task 0.5). Related: Plan 00632, Plan 00476.

## Success Criteria

- [ ] A worker seat, sub-agent, forged envelope, relay text or file write
  cannot start a release (tests).
- [ ] A major version cannot be called by the coordinator (test).
- [ ] A call is single use per version across worktrees (test) and stopped
  at the tag across clones (test).
- [ ] Tag and publish through any respelling are denied without a verified
  release (tests).
- [ ] A human `/release` behaves as today for the human (test).
- [ ] Release-bound items recorded in the pending-release holding area
  (`CLAUDE/UPGRADES/UNRELEASED/release-notes/` and
  `CLAUDE/UPGRADES/UNRELEASED/config-changes/`).

## Delivery & Milestones

- Design revisions 1-3 filed and reviewed twice (PR 316).
- Design revision 4 after the owner's Q25 ruling.
