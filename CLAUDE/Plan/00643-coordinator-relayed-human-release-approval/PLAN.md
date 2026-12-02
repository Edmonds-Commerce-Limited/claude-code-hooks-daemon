# Plan 00643: coordinator relayed human release approval

**Status**: Not Started
**Created**: 2026-12-02
**Owner**: dev
**Priority**: High
**Recommended Executor**: Opus
**Execution Strategy**: Sub-Agent Orchestration

## Overview

Owner request (typed in session): "we need to set things up so that the
coordinator can approve releases directly without needing me to manually join
this session". Today a release starts only when a human types `/release` in
the current session (RELEASING.md "A RELEASE IS HUMAN-GATED"). A coordinator
is a peer agent with no authority, so its word can never be the approval.

This plan adds a second route: a release may start when the invocation CITES
a questions-room line that a declared human of the team sent, verified on the
homeserver through `teamchat verify` (Plan 00634's machinery), bound to the
repository, the exact version and the `main` commit, inside a bounded window,
and single use. It also adds a creation gate on `untracked/release-state.json`,
which nothing guards today, and records the authorising event in that file
for audit. A human typing `/release` keeps working unchanged.

**Design only.** The full design, the verification order, the risk register
and the test catalogue are in [DESIGN.md](DESIGN.md). No code is written until
an independent security review of DESIGN.md and the owner's answers below.

## Goals

- `/release X.Y.Z team=<T> question=<$qid> approval=<$aid>` starts a release
  only when every check in DESIGN.md section 4 passes; any failure refuses.
- The coordinator's relay text is never an input; only the verified event.
- One approval authorises one release of one version of one repository from
  one `main` commit, once.
- The state file records the authorising event ids and approver.
- `accept-wip`, `hotfix`, release withdrawal and abort recovery stay
  human-only (DESIGN.md section 7).

## Non-Goals

- Giving a coordinator (or any role) authority of its own.
- Changing Plan 00634's push/delete/merge cite or its advise-only ruling.
- The readiness GO of Plan 00632 as a release authorisation.
- Approving a release from anything but the questions room.

## Tasks

### Phase 0: Gates before any code

- [ ] ⬜ **Task 0.1**: Confirm the `teamchat verify` contract points DESIGN.md
  section 10 depends on (`text`/`body_sha256`, `from`, a non-human question
  line's record and tag), from a live v2 seat; shared with Plan 00634
  Task 2.4. Redesign any check whose assumption fails.
- [ ] ⬜ **Task 0.2**: Independent security review of DESIGN.md (fresh Opus
  agent given the design and 00634's code, not this plan's conclusions); file
  its report under `subagent-reports/` and fold findings back into DESIGN.md.
- [ ] ⬜ **Task 0.3**: Record the owner's answers to O1-O6.

### Phase 1: RED

- [ ] ⬜ **Task 1.1**: Unit tests for `utils/release_approval.py` with a fake
  verifier, clock, git reader and temp ledger: happy path, one test per
  refusal, and the replay, forgery, relay-text and phrase suites (DESIGN.md
  section 9).
- [ ] ⬜ **Task 1.2**: Tests for `release_authorisation_gate` (Write/Edit
  create and change, Bash write shapes, `rm`, cited `mode: hotfix`, the
  in-session route in advise and block).
- [ ] ⬜ **Task 1.3**: `invoke.sh` tests: partial or malformed cite, cite with
  `hotfix`/`accept-wip`/bump type, and no-cite output unchanged.
- [ ] ⬜ **Task 1.4**: Downstream tests: merge freeze, tag and publish refuse a
  state file without a valid `authorisation` block or ledger entry.

### Phase 2: GREEN

- [ ] ⬜ **Task 2.1**: `utils/release_approval.py` on 00634's verifier,
  `parse_cite` and `CiteLedger` (new act class `release`); extend the parsed
  record with `text` and `from` without logging either.
- [ ] ⬜ **Task 2.2**: `bin/hooks-daemon release-approval check` (dry run,
  never consumes).
- [ ] ⬜ **Task 2.3**: `release_authorisation_gate` PreToolUse handler, rule id,
  config (`release_approval.cited.enabled` off, `approvers` empty,
  `max_age_seconds`, `in_session_mode: advise`).
- [ ] ⬜ **Task 2.4**: Ledger path added to `write_protected_paths`.
- [ ] ⬜ **Task 2.5**: `invoke.sh` cite parsing and Stage 0b; SKILL.md usage
  line; RELEASING.md "The rule" table, state file schema (`authorisation`
  block) and section 7's human-only list.
- [ ] ⬜ **Task 2.6**: `release_merge_freeze`, tag and publish checks read the
  `authorisation` block; `release_blocker` names the route.

### Phase 3: Verify and ship

- [ ] ⬜ **Task 3.1**: Targeted QA, then the full gate via the coordinator.
- [ ] ⬜ **Task 3.2**: Acceptance test: a dry-run cited release against a
  test team, through Stage 0, then abort.
- [ ] ⬜ **Task 3.3**: Release note and config-changes manifest in
  `CLAUDE/UPGRADES/UNRELEASED/`.

## Owner decisions (open)

- **O1**: May `accept-wip` also be approved by a cite (a second phrase,
  `APPROVE RELEASE ... ACCEPT-WIP`)? Proposed: no.
- **O2**: Bind the approval to the `main` sha (any later merge needs a fresh
  approval)? Proposed: yes.
- **O3**: Approval window. Proposed: 4 hours.
- **O4**: Who may approve: a configured `approvers` list (proposed) or any
  declared human of the team?
- **O5**: Flip the in-session route's transcript check from `advise` to
  `block`, closing today's unenforced gap? Proposed: advise first, block after
  one release.
- **O6**: May a major version be released on a cite? Proposed: no.

## Dependencies

- Plan 00634 (verifier, cite grammar, `CiteLedger`; its Task 2.4 live check).
- Plan 00631 (seat and team probe). Related: Plan 00632 (GO), Plan 00476
  (release PR and CI gate). The dedupe scout suggested folding into 00634;
  kept separate because 00634 is owner-ruled advise-only and this route must
  block from its first commit.

## Success Criteria

- [ ] No path accepts relay text, a peer line or a role as release approval
  (tests).
- [ ] Every DESIGN.md section 4 refusal is tested and fails closed.
- [ ] A replayed approval is refused for the same and for another version.
- [ ] A human `/release` with no cite behaves as today (test).
- [ ] Release-bound items recorded in the pending-release holding area
  (`CLAUDE/UPGRADES/UNRELEASED/release-notes/` and
  `CLAUDE/UPGRADES/UNRELEASED/config-changes/`).

## Delivery & Milestones

- Design filed for security review.
