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
repository, the exact version and the fetched `origin/main` commit, inside a
bounded window, and single use across every worktree. It also adds an
enforced (`block`) creation gate on `untracked/release-state.json`, which
nothing guards today, binds the in-session route to the human's own
`/release` record (version, arguments, time), records the authorising event
in the state file for audit, and re-verifies against the bus or the
transcript at merge, tag and publish. A human typing `/release` types and
sees the same thing as today.

**Design only, revision 3.** Two adversarial reviews of PR 316 returned
REQUEST CHANGES; [DESIGN.md](DESIGN.md) sections 11 and 15 map each finding
to its answer, and the JOURNAL records both. After the second review the
cited route needs a GitHub-side boundary anyway (section 13), so section 14
**recommends a smaller alternative**: the human approves a protected GitHub
environment for the tag-and-publish job, and the coordinator only asks. The
owner chooses (O8). No code is written until that choice and a passing
review.

## Goals

- `/release X.Y.Z team=<T> approval=<$aid>` starts a release only when every
  check in DESIGN.md section 4 passes; any failure refuses.
- The cited route cannot be enabled unless the in-session check is `block`.
- The coordinator's relay text is never an input; only the verified event.
- One approval authorises one release of one version of one repository from
  one `main` commit, once.
- The state file records the authorising event ids and approver.
- `accept-wip`, `hotfix`, a major version, re-starting after an abort and
  release withdrawal stay human-only, each with a named enforcement point
  (DESIGN.md section 7).

## Non-Goals

- Giving a coordinator (or any role) authority of its own.
- Changing Plan 00634's push/delete/merge cite or its advise-only ruling.
- The readiness GO of Plan 00632 as a release authorisation.
- Approving a release from anything but the questions room.

## Tasks

### Phase 0: Gates before any code

- [ ] ⬜ **Task 0.1**: Confirm the `teamchat verify` contract points DESIGN.md
  section 12 depends on (`text`/`body_sha256`, `from`, the human record's
  `question` tag), from a live v2 seat; shared with Plan 00634 Task 2.4.
  Redesign any check whose assumption fails.
- [ ] 🔄 **Task 0.2**: Independent security review of DESIGN.md. Round 1:
  REQUEST CHANGES (F1-F8), answered in revision 2. Round 2: a fresh reviewer
  on revision 2; file its report under `subagent-reports/`.
- [ ] ⬜ **Task 0.3**: Record the owner's rulings on O1-O6.
- [ ] ⬜ **Task 0.4**: Establish which of `.claude/init.sh`'s fail-open
  forwarder states (venv missing, version mismatch, not installed, repo
  unconfigured, CI enforced) an agent can induce, and CLOSE each (DESIGN.md
  section 8, R14). A precondition: `cited.enabled` stays refused until done.
- [ ] ⬜ **Task 0.5**: DEPENDENCY, not built here: the coordinator's separate
  bug fix to the human-prompt classifier (`human_presence` rejects every
  slash-command record via the `skill_scan` exclude markers). This plan needs
  it to accept a human-typed `/release` and reject a Skill-tool one, proven
  on real captured records. O5 `block` waits for it.
- [ ] ⬜ **Task 0.6**: Owner choice O8 (cited route vs GitHub environment
  gate) and, for the cited route, O7 (GitHub tag ruleset and environment
  reviewers) configured by a repository admin.
- [ ] ⬜ **Task 0.7**: Confirm the team's declared-human list is held on the
  homeserver and no agent seat can write it (O4; with Task 0.1).

### Phase 1: RED

- [ ] ⬜ **Task 1.1**: Unit tests for `utils/release_approval.py` with fakes
  (verifier, clock, git reader with fetch failure, slate checker, transcript
  reader, temp common dir): happy path, one test per refusal, and the replay
  (including two worktrees racing the file lock), forgery, relay-text and
  phrase suites (DESIGN.md section 10).
- [ ] ⬜ **Task 1.2**: Tests for `release_authorisation_gate`: Write/Edit
  create and change, `slate`/`mode` re-derivation, Bash write shapes, `rm`,
  handler error denies, and the in-session suite (invented uuid, peer origin,
  version, arguments and time binding, re-authorisation).
- [ ] ⬜ **Task 1.3**: `invoke.sh` tests: partial or malformed cite, cite with
  `hotfix`/`accept-wip`/bump type, and no-cite output unchanged.
- [ ] ⬜ **Task 1.4**: Outward re-check tests: merge, tag and publish deny on a
  bus refusal, a missing transcript record, a tag already on `origin`, or no
  `authorisation` block; a forged ledger row does not pass them.
- [ ] ⬜ **Task 1.5**: Config validation test: `cited.enabled: true` with
  `in_session_mode` not `block` is rejected. Daemon-stop guard test.

### Phase 2: GREEN

- [ ] ⬜ **Task 2.1**: `utils/release_approval.py` on 00634's verifier,
  `parse_cite` and `parse_verify_answer`; extend the parsed record with
  `text` and `from` without logging either.
- [ ] ⬜ **Task 2.2**: Shared ledger in the git common dir with `fcntl.flock`,
  approval and version-claim entries; in `write_protected_paths` as a speed
  bump only.
- [ ] ⬜ **Task 2.3**: `bin/hooks-daemon release-approval check` (dry run,
  never consumes).
- [ ] ⬜ **Task 2.4**: `release_authorisation_gate` PreToolUse handler and rule
  id, `block` only; config `release_approval.cited.enabled` (off),
  `approvers` (empty = any declared human), `max_age_seconds` (14400),
  `in_session_mode` (`block`), `in_session_max_age_seconds`.
- [ ] ⬜ **Task 2.5**: `slate` field and in-process slate re-check; `mode`
  and `accept-wip` honoured only from the human record.
- [ ] ⬜ **Task 2.6**: `release_outward_gate`: deny-by-default tag/publish verb
  classifier (interpreters included); re-checks from the bus (cited) or the
  hook input's own transcript, scanned whole (in-session); tagged commit's
  first parent and diff scope; tag and GitHub release absent on the remote.
  Merge freeze extended to the release PR's own merge; `release_blocker`
  names the route.
- [ ] ⬜ **Task 2.6b**: Add the config, this plan's handlers and tests,
  `.claude/project-handlers/` and `.claude/init.sh` to
  `write_protected_paths` (DESIGN.md section 13, defence in depth).
- [ ] ⬜ **Task 2.7**: Deny `hooks-daemon stop` and daemon kills while a
  release is in flight in any worktree; the Task 0.4 fail-open fixes.
- [ ] ⬜ **Task 2.8**: `invoke.sh` cite parsing and Stage 0b; SKILL.md usage
  line; RELEASING.md "The rule" table, state file schema (`authorisation`,
  `slate`) and the human-only list.

### Phase 3: Verify and ship

- [ ] ⬜ **Task 3.1**: Targeted QA, then the full gate via the coordinator.
- [ ] ⬜ **Task 3.2**: Acceptance test: a dry-run cited release against a
  test team, through Stage 0, then abort.
- [ ] ⬜ **Task 3.3**: Release note and config-changes manifest in
  `CLAUDE/UPGRADES/UNRELEASED/`.

## Owner decisions (open; the design currently assumes these)

- **O1**: May `accept-wip` also be approved by a cite? Assumed: no.
- **O2**: Bind the approval to the `origin/main` sha (any later merge needs a
  fresh approval)? Assumed: yes.
- **O3**: Approval window. Assumed: 4 hours.
- **O4**: Who may approve? Assumed: any declared human of the team (an
  optional `approvers` list can narrow it).
- **O5**: Enforce the in-session check as `block`? Assumed: yes, but ONLY
  after the Task 0.5 classifier fix lands (without it `block` denies every
  human `/release`), and the cited route cannot be enabled otherwise. Reason:
  in `advise` an agent can write an `in_session` block with an invented
  prompt id, so the cited route would sit beside an unguarded door. Cost: a
  human whose transcript cannot be read must re-type `/release`.
- **O6**: May a major version be released on a cite? Assumed: no (check 15).
- **O7** (owner/infra): configure GitHub so only a human can create `v*`
  tags (tag ruleset) and the `release-assets` publish environment needs a
  human reviewer. Required for the cited route (DESIGN.md section 13).
- **O8**: Build the cited route (all of the above), or the recommended smaller
  alternative: the tag-and-publish job runs behind a protected GitHub
  environment the human approves in the GitHub UI, and the coordinator only
  asks (DESIGN.md section 14)?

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
- [ ] A human `/release` with no cite behaves as today for the human (test),
  and a state file with an invented or peer-origin `in_session` record is
  denied (test).
- [ ] Tag and publish re-verify from the bus or the transcript; a forged
  ledger does not pass them (test).
- [ ] Release-bound items recorded in the pending-release holding area
  (`CLAUDE/UPGRADES/UNRELEASED/release-notes/` and
  `CLAUDE/UPGRADES/UNRELEASED/config-changes/`).

## Delivery & Milestones

- Design filed for security review.
