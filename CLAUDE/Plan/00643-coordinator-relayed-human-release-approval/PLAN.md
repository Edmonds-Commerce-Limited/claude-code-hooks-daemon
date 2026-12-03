# Plan 00643: coordinator relayed human release approval

**Status**: In Progress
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

**Final design record, revision 5** ([DESIGN.md](DESIGN.md)). Three
independent reviews shaped it (JOURNAL/); the design is now **safe by
construction**: the coordinator route ships DISABLED, and can be enabled only
when (a) a GitHub `v*` tag ruleset, kept as code in this repo, is live and
proven at every use, so no tag can exist unless the `release-tag` workflow
made it after its own checks, and (b) every agent-inducible fail-open
forwarder state is closed. The local hooks are defence in depth.
Implementation is reviewed per code PR, not by further design rounds.
Revisions 1-3 (a cited human approval) are in [DESIGN-v3.md](DESIGN-v3.md).

## Goals

- A verified coordinator of a pinned team can call a minor or patch release
  with no human message; nothing else can.
- A major, `hotfix` and `accept-wip` stay human-only.
- No tag exists unless GitHub's ruleset-backed workflow created it.
- No agent creates the release state file or the audit records; the
  authorising event id is recorded.

## Non-Goals

- Making the human the safety net for minor and patch releases.
- Using a role as authority for anything except starting a minor or patch
  release.
- Changing the release pipeline's blocking gates.

## Tasks

### Phase 0: Prerequisites

- [ ] ⬜ **Task 0.1**: Confirm the teamchat contract for Phase 2: `verify` on
  a SEAT's questions-room line with its `text`; the sender's role from a
  homeserver-held roster no agent seat can write (shared with Plan 00634
  Task 2.4). Without it Phase 2 is not built.
- [ ] ⬜ **Task 0.4**: BLOCKING prerequisite of enable. Close each
  `.claude/init.sh` fail-open forwarder state (CI enforced, repo
  unconfigured, venv missing, not installed, version mismatch), one test per
  state; record completion as a write-protected marker (DESIGN.md section 7).
  Add this task's new source files to the protected list in the same PR that
  creates them. The marker itself is created by a human (it is already
  protected).
- [ ] ⬜ **Task 0.5**: DEPENDENCY (the coordinator's separate PR): the
  human-prompt classifier accepts a human-typed slash command and rejects a
  Skill-tool one. Needed by Task 1.7 only.

### Phase 1: Implementable first (no teamchat contract), in order

Each task is one PR, independently shippable behind
`release_call.enabled: false`, and each hardens today's human release on its
own.

- [x] ✅ **Task 1.1**: Protected config. Add the `release_call` config block
  (`enabled` false, `teams` empty, `window_seconds` 14400) with validation
  refusing `enabled: true` without the ruleset file and the Task 0.4 marker;
  add the gate's files to `write_protected_paths` (review 3 F7). Built as
  `config/release_call.py`: the block lives in its own file
  `.claude/release-call/release-call.yaml` (a `release_call` key in the main
  config is refused), and the marker is
  `.claude/release-call/fail-open-states-closed`. Protected now: those two,
  the ruleset file and `config/release_call.py`. `enabled: true` is also
  refused unless that guard is enabled with scope `ALL` and lists each of them
  (in a client, the installed `.claude/hooks-daemon/src/.../release_call.py`
  instead of the repository's), so lifting an entry turns the route off. A
  refused block keeps the route off and is reported by daemon degraded mode,
  `config validate` and a CLI warning, never a startup failure.
- [ ] ⬜ **Task 1.1a**: Later gates re-check at use time: Tasks 1.5 and 1.6
  call `load_release_call` when they act, not only at config load (review of
  PR 345; the load-time check has a time-of-check gap).
- [ ] ⬜ **Task 1.1b**: The `write_protected_paths` guard allows an
  interpreter one-liner that opens a protected path for writing (a `python3 -c` string calling `open(path, 'w')`). Close it in that handler with a
  test, or record it as accepted (review of PR 345; niggles ledger 00474).
- [ ] ⬜ **Task 1.1c**: A non-regular file (a named pipe) at the release-call
  config path blocks the config read, and with it daemon startup. Refuse
  anything but a regular file before reading, with a test (re-review of PR
  345; niggles ledger 00474).
- **Every later task that adds a gate source** adds it BOTH to the
  `write_protected_paths` list in `.claude/hooks-daemon.yaml` AND to
  `GATE_FILE_PATHS` in `config/release_call.py`; without the second,
  enabling the route never requires it.
- [ ] ⬜ **Task 1.2**: Version class from tags: strict-semver maximum over
  `^v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$` on `origin`; patch+1 or
  minor+1; version freeness on `origin` and GitHub releases (review 3 F4).
  Pure library plus tests.
- [ ] ⬜ **Task 1.3**: GitHub boundary as code: `.github/rulesets/release-tags.json`,
  `scripts/github/apply_rulesets.py` (admin-run), and `release-tag.yml`
  (first parent and CI, diff scope, version class via Task 1.2's rules,
  `release-major` environment for a major, existing tag). Plus the ruleset
  proof library (ruleset equal to the file, credential not bypass, not
  admin). Applying it on GitHub is the owner/infra step O7. Add this task's
  new source files to the protected list in the same PR that creates them.
  The ruleset file is already protected, so a human lands it.
- [ ] ⬜ **Task 1.4**: Common-dir records and ledger under `fcntl.flock`;
  single use per version; any-worktree in-flight check.
- [ ] ⬜ **Task 1.5**: Hook-bound caller identity: the PreToolUse one-shot
  binding for an exact `bin/hooks-daemon release-start ...` Bash call, and
  the daemon-side `release-start` that consumes it (review 3 F3); then
  `release_state_gate` (agents cannot create the state file or records).
  Add this task's new source files to the protected list in the same PR that
  creates them.
- [ ] ⬜ **Task 1.6**: `release_outward_gate`: deny-by-default tag/publish
  verbs including `curl`/`wget` to `api.github.com`, bare tag pushes,
  `push.followTags` and tag refspec config, aliases, opaque scripts; with a
  release in flight only `gh workflow run release-tag.yml` for the recorded
  version passes. Plus the `hooks-daemon stop` guard during a release. Add
  this task's new source files to the protected list in the same PR that
  creates them.
- [ ] ⬜ **Task 1.7**: Human route through `release-start --human`: hook
  input's own transcript scanned whole; records only until Task 0.5 lands,
  then gates.

### Phase 2: The coordinator call (after Task 0.1), one PR

- [ ] ⬜ **Task 2.1**: `utils/release_call.py` (DESIGN.md section 3), each
  refusal tested first, with forgery, replay and relay-text suites. Add this
  task's new source files to the protected list in the same PR that creates
  them.
- [ ] ⬜ **Task 2.2**: `release-start --call` through the Task 1.5 binding;
  pinned `teams`.
- [ ] ⬜ **Task 2.3**: Re-verification of the call before
  `gh workflow run release-tag.yml` and the release PR's merge.
- [ ] ⬜ **Task 2.4**: `invoke.sh` `team=`/`call=`; SKILL.md usage;
  RELEASING.md "A RELEASE IS HUMAN-GATED" for both routes, the
  `authorisation` block and the DESIGN.md section 9 table.
- [ ] ⬜ **Task 2.5**: Amend Plan 00631's role-gate invariant and Plan 00634's
  "role as approval" non-goal for this one act, in the same PR.

### Phase 3: Enable (human)

- [ ] ⬜ **Task 3.1**: After Task 0.4 and O7: a human applies the ruleset,
  sets `release_call.teams` and `enabled: true`; a dry-run call against a
  test version, then abort.

### Phase 4: Ship

- [ ] ⬜ **Task 4.1**: Targeted QA per PR; full gate via the coordinator.
- [ ] ⬜ **Task 4.2**: Release note and config-changes manifest per PR in
  `CLAUDE/UPGRADES/UNRELEASED/`.

## Owner decisions

Settled (Q25): the coordinator may call minor and patch releases; a major is
human-only.

Open:

- **O-H**: `hotfix` by the coordinator? Proposed: **no, human-only for now**,
  because the hotfix fast path already accepts in-flight work
  (`release-slate-check --accept` at Step 1a) and cuts Steps 10 and 12 to a
  human-listed range, so allowing it would contradict O-W.
- **O-W**: `accept-wip` by the coordinator? Proposed: no.
- **O-C**: the caller must be the team's DECLARED coordinator only, or any
  seat with duty coordinator? Proposed: declared only.
- **O3**: the call's window. Proposed: 4 hours.
- **O7** (owner/infra, required before enable): apply the tag ruleset and the
  `release-major` environment from the repo's IaC files; confirm the agents'
  GitHub credential is neither a bypass actor nor a repository admin.

## Dependencies

- Plan 00634 (verify runner, cite grammar, refusal style; Task 2.4 live
  check), Plan 00631 (seat, team and role probe), the classifier fix (Task
  0.5). Related: Plan 00632, Plan 00476.

## Success Criteria

- [ ] A worker seat, sub-agent, forged envelope, relay text, file write or
  unbound CLI call cannot start a release (tests).
- [ ] A major cannot be called by the coordinator, including with a rogue
  pre-release tag present (test).
- [ ] No `v*` tag can be created except by `release-tag.yml` (ruleset proof
  test; live check at enable).
- [ ] `release_call.enabled: true` is refused without the ruleset proof and
  the Task 0.4 marker (test).
- [ ] A human `/release` behaves as today for the human (test).
- [ ] Release-bound items recorded in the pending-release holding area
  (`CLAUDE/UPGRADES/UNRELEASED/release-notes/` and
  `CLAUDE/UPGRADES/UNRELEASED/config-changes/`).

## Delivery & Milestones

- Design revisions 1-3 (cited human approval), two reviews (PR 316).
- Revision 4 after the owner's Q25 ruling; third review.
- Revision 5: final design record, safe by construction.
