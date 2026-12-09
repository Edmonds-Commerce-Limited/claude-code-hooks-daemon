# Plan 00643: release seat starts /release without a human typing it

**Status**: In Progress
**Created**: 2026-12-02
**Owner**: dev
**Priority**: High
**Recommended Executor**: Opus
**Execution Strategy**: Sub-Agent Orchestration

## Overview

Scope (revision 6): the release seat starts `/release` for a minor or patch
without a human typing it; everything else about a release is unchanged.

Origin: "we need to set things up so that the coordinator can approve
releases directly without needing me to manually join this session". The
owner then ruled (Q25, verified human event
`$RKEjfTxHtEhp6HReahVIAuEd8wTxzEOEoPIhmUbuTOc`): the coordinator calls minor
and patch releases; a major stays human-only; the daemon's own QA, CI and
review are the quality gate, and the release is a lifecycle trigger.

The owner then re-scoped it (Q30, verified owner words relayed by the
coordinator), asking why tag creation had become a GitHub workflow: the
existing `/release` process "is clear and robust and works - all that needs
to happen is that a coordinator can trigger a /release", and the release
seat "should be the single hooks daemon seat that can run releases". Per the
owner's ruling in lts-ops Q30, that seat is the one this daemon runs in:
the hooks-daemon team's coordinator seat. Only that seat may use the agent
route (O-S, below).

**Design record, revision 6** ([DESIGN.md](DESIGN.md); what changed and why
is at its top). The release seat starts `/release` itself for a minor or
patch; there is no cross-seat call and no GitHub tag workflow or ruleset.
The existing flow in `CLAUDE/development/RELEASING.md` is unchanged: the tag
and release are made in the seat (Step 14). The route ships DISABLED. The
local hooks (Tasks 0.4, 1.5, 1.6) are the whole boundary; the residual risk
this leaves is in DESIGN.md section 6, as the planner's reading, to confirm
with the owner. Which seat is the release seat, its team and its
signing key are settled outside this plan. Revisions 1-3 are in
[DESIGN-v3.md](DESIGN-v3.md); revision 5 is in git history.

## Goals

- The release seat can start `/release` for a minor or patch with no human
  typing it; nothing else can start one without a human.
- A major stays human-only (Q25); `hotfix` and `accept-wip` are proposed
  human-only (O-H, O-W).
- With a release in flight, only the existing release flow's own tag and
  publish commands for the recorded version pass the local hooks, and a
  human `/release` passes unchanged.
- No agent creates the release state file or the audit records.

## Non-Goals

- Making the human the safety net for minor and patch releases.
- A GitHub tag workflow, tag ruleset or `release-major` environment
  (dropped by the owner's ruling, 2026-12-03).
- A cross-seat release call or verifying another seat's team or role.
- Deciding which seat is the release seat, or setting up its team or
  signing key (settled outside this plan). How the daemon recognises that
  seat IS this plan's work (O-S).
- Changing the release pipeline's blocking gates or the `/release` steps.

**Owner ruling Q7 (2026-12-09): the agent release route is cancelled; a human's teamchat `/release` (`release-authorise`) is enough. Only Task 1.1d stays open; the plan then closes. Urgent releases while the owner is away: GitHub issue #585.**

## Tasks

### Phase 0: Prerequisites

- **Task 0.1**: Dropped by the owner's ruling, 2026-12-03 (Q30). It was the
  teamchat `verify`-a-seat's-line and roster-role contract for a cross-seat
  call; there is no cross-seat call.
- [x] ❌ **Task 0.4** (cancelled by the Q7 ruling): BLOCKING prerequisite of enable. Close each
  `.claude/init.sh` fail-open forwarder state (CI enforced, repo
  unconfigured, venv missing, not installed, version mismatch), one test per
  state; record completion as a write-protected marker (DESIGN.md section 7).
  Add this task's new source files to the protected list in the same PR that
  creates them. The marker itself is created by a human (it is already
  protected).
- [x] ❌ **Task 0.5** (cancelled by the Q7 ruling): DEPENDENCY (the coordinator's separate PR): the
  human-prompt classifier accepts a human-typed slash command and rejects a
  Skill-tool one. Needed by Task 1.7 only.

### Phase 1: Local gates, in order

Each task is one PR, independently shippable behind
`release_call.enabled: false`, and each hardens today's human release on its
own.

- [x] ✅ **Task 1.1**: Protected config (ruleset and `teams` parts
  superseded by Task 1.1d). Add the `release_call` config block (`enabled`
  false, `teams` empty, `window_seconds` 14400) with validation refusing
  `enabled: true` without the ruleset file and the Task 0.4 marker; add the
  gate's files to `write_protected_paths` (review 3 F7). Built as
  `src/claude_code_hooks_daemon/config/release_call.py`: the block lives in
  its own file `.claude/release-call/release-call.yaml` (a `release_call` key
  in the main config is refused), and the marker is
  `.claude/release-call/fail-open-states-closed`. Protected now: those two,
  the ruleset file and that module. `enabled: true` is also
  refused unless that guard is enabled with scope `ALL` and lists each of them
  (in a client, the installed `.claude/hooks-daemon/src/.../release_call.py`
  instead of the repository's), so lifting an entry turns the route off. A
  refused block keeps the route off and is reported by daemon degraded mode,
  `config validate` and a CLI warning, never a startup failure.
- [x] ❌ **Task 1.1a** (cancelled by the Q7 ruling): Later gates re-check at use time: Tasks 1.5 and 1.6
  call `load_release_call` when they act, not only at config load (review of
  PR 345; the load-time check has a time-of-check gap).
- [x] ❌ **Task 1.1b** (cancelled by the Q7 ruling): The `write_protected_paths` guard allows an
  interpreter one-liner that opens a protected path for writing (a
  `python3 -c` string calling `open(path, 'w')`). Close it in that handler
  with a test, or record it as accepted (review of PR 345; niggles ledger
  00474).
- [x] ❌ **Task 1.1c** (cancelled by the Q7 ruling): A non-regular file (a named pipe) at the release-call
  config path blocks the config read, and with it daemon startup. Refuse
  anything but a regular file before reading, with a test (re-review of PR
  345; niggles ledger 00474).
- [ ] ⬜ **Task 1.1d**: Drop the ruleset requirement from the merged Task 1.1
  (owner's ruling, 2026-12-03). In
  `src/claude_code_hooks_daemon/config/release_call.py`: remove
  `RELEASE_TAG_RULESET_PATH` from `ENABLE_PRECONDITION_PATHS`,
  `_NON_EMPTY_PRECONDITIONS` and `GATE_FILE_PATHS`, and the ruleset wording
  of the refusal message and docstrings; in `.claude/hooks-daemon.yaml`
  remove `.github/rulesets/release-tags.json` from `write_protected_paths`.
  RETIRE the `require_usable_teams` validator's "enabled needs at least one
  team" rule (today `enabled: true` with empty `teams` fails), and retire
  `window_seconds`, which served only the cross-seat call. Retire `teams`
  too, unless O-S's open item keeps it as the pin for team `hooks-daemon`. Small code change with tests first, one PR.
- **Every later task that adds a gate source** adds it BOTH to the
  `write_protected_paths` list in `.claude/hooks-daemon.yaml` AND to
  `GATE_FILE_PATHS` in that module; without the second, enabling the route
  never requires it.
- [x] ❌ **Task 1.2** (cancelled by the Q7 ruling): Version class from tags: strict-semver maximum over
  `^v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$` on `origin`; patch+1 or
  minor+1; version freeness as no such tag on `origin` (review 3 F4; no
  GitHub-release check). Pure library plus tests.
- **Task 1.3**: Dropped by the owner's ruling, 2026-12-03 (Q30): no
  `release-tag.yml`, no `.github/rulesets/release-tags.json`, no
  `apply_rulesets.py`, no ruleset proof library, no `release-major`
  environment. Tags stay made in the seat by the existing flow.
- [x] ❌ **Task 1.4** (cancelled by the Q7 ruling): Common-dir records and ledger under `fcntl.flock`;
  single use per version; any-worktree in-flight check.
- [x] ❌ **Task 1.5** (cancelled by the Q7 ruling): Hook-bound caller identity: the PreToolUse one-shot
  binding for an exact `bin/hooks-daemon release-start ...` Bash call, and
  the daemon-side `release-start` that consumes it (review 3 F3); then
  `release_state_gate` (agents cannot create the state file or records).
  Add this task's new source files to the protected list in the same PR that
  creates them.
- [x] ❌ **Task 1.6** (cancelled by the Q7 ruling): `release_outward_gate`, now the whole outward
  boundary: deny-by-default tag/publish verbs including `curl`/`wget` to
  `api.github.com`, bare tag pushes, `push.followTags` and tag refspec
  config, aliases, opaque scripts. With a release in flight it allows
  EXACTLY RELEASING.md Step 14's own commands for the recorded version (the
  allowlist in DESIGN.md section 6), after Task 2.3's re-verification, and
  denies everything else. A human `/release` must pass unchanged (test).
  Plus the `hooks-daemon stop` guard during a release. Add this task's new
  source files to the protected list in the same PR that creates them.
- [x] ❌ **Task 1.7** (cancelled by the Q7 ruling): Human route through `release-start --human`: hook
  input's own transcript scanned whole; records only until Task 0.5 lands,
  then gates.
  Partly delivered, minimal form (owner ruling 2026-12-07): the human-via-
  teamchat route as `bin/hooks-daemon release-authorise` (core/
  release_authorise.py, config `release_authorise.teams`); the terminal route
  and the gate over `release-start` stay open under this task.

### Phase 2: The release seat's start (after O-S), one PR

- **Task 2.1**: Dropped by the owner's ruling, 2026-12-03 (Q30): no
  verification of another seat's call, team or role, no forgery/relay-text
  suites for a call.
- [x] ❌ **Task 2.2** (cancelled by the Q7 ruling): Re-scoped: the agent route of `release-start` for a
  minor or patch, through the Task 1.5 binding, admitted only for the
  release seat (identity per O-S) and only with `release_call.enabled`; no
  `--call`, no pinned teams. Checks: DESIGN.md section 3. Add new source
  files to the protected list in the same PR.
- [x] ❌ **Task 2.3** (cancelled by the Q7 ruling): Re-verification of the start (record valid, version
  class and freeness, `origin/main` sha unchanged since the start, or the
  merged release PR on it) before the tag push and before the release PR's
  merge.
- [x] ❌ **Task 2.4** (cancelled by the Q7 ruling): SKILL.md usage; RELEASING.md "A RELEASE IS
  HUMAN-GATED" for both routes, the `authorisation` block and the DESIGN.md
  section 9 table. No `team=`/`call=` arguments.
- [x] ❌ **Task 2.5** (cancelled by the Q7 ruling): Re-scoped: amend Plan 00631's role-gate invariant and
  Plan 00634's "role as approval" non-goal. This is in scope while O-S's
  proposal stands, because it recognises the release seat by its role,
  coordinator of team `hooks-daemon`. Drop the task if O-S settles on
  another mechanism.

### Phase 3: Enable (human)

- [x] ❌ **Task 3.1** (cancelled by the Q7 ruling): After Tasks 0.4, 1.1d and O-S: a human sets
  `enabled: true` (with no `teams` entry unless O-S keeps it as the team
  pin, plus the role and signing-key pin O-S settles); a dry-run start against a test version,
  then abort. No ruleset step.

### Phase 4: Ship

- [x] ❌ **Task 4.1** (cancelled by the Q7 ruling): Targeted QA per PR; full gate via the coordinator.
- [x] ❌ **Task 4.2** (cancelled by the Q7 ruling): Release note and config-changes manifest per PR in
  `CLAUDE/UPGRADES/UNRELEASED/`.

## Owner decisions

Settled: Q25 (minor and patch without a human; a major human-only) and Q30
(the existing `/release` flow stays and a coordinator can trigger it; no
GitHub tag workflow; a single release seat). Which earlier items still apply:

- **O-H** (`hotfix` by the agent route): still open, proposed human-only
  (the hotfix fast path implies `accept-wip`, DESIGN.md section 9).
- **O-W** (`accept-wip` by the agent route): still open, proposed
  human-only.
- **O-C** (declared or duty coordinator): no longer applies; there is no
  caller seat to classify.
- **O3** (the call's window): no longer applies; there is no call to age.
- **O7** (apply the tag ruleset): dropped with Task 1.3.

Open:

- **O-R** (to confirm with the owner): the residual risk in DESIGN.md
  section 6 is the planner's reading of the owner's direction, not an
  acceptance the owner stated.
- **O-S**: which session is the release seat (the one session allowed the
  agent route) is settled. It is the hooks-daemon team's coordinator seat
  on the home LTS dev VM. Only that seat may use the agent route to start
  `/release`; a human `/release` is unchanged. Source: the owner's ruling
  in the lts-ops questions room, Q30 (2026-12-03 15:29Z), naming that
  session "the team's one release seat". The lts-ops coordinator cited Q30
  on 2026-12-04, and it is also recorded in lts-infra Plan 00212 (status
  line; reports/coordinator-on-home-0312.md). This seat cannot read the
  lts-ops questions room, so the quote is as the coordinator gave it.
  Recognition, proposed and agreed by the lts-ops coordinator (not yet the
  owner): the seat's teamchat role, the coordinator of team `hooks-daemon`
  as `teamchat status --team hooks-daemon` reports it. Add its pinned
  signing key, whose fingerprint is in lts-infra Plan 00212's journal
  (entry 111451Z-finding-49e39c). Recognition by role brings Task 2.5 into
  scope. Still open: whether that team name reuses `teams` as the team pin
  (Tasks 1.1d and 3.1). Phase 2 and the enable step wait on it.

## Dependencies

- The release seat's setup, settled outside this plan (O-S).
- The classifier fix (Task 0.5), for Task 1.7.
- Plan 00634: its verify runner, cite grammar and live check are no longer
  needed (they served the cross-seat call); its refusal style may still be
  reused. Plan 00631: its role probe is needed only if O-S uses a role; its
  seat probe only if O-S uses it. Related: Plan 00632, Plan 00476.

## Success Criteria

- [x] (cancelled, Q7) A sub-agent, a non-release seat, a file write or an unbound CLI call
  cannot start a release without a human (tests).
- [x] (cancelled, Q7) The agent route refuses a major, `hotfix` and `accept-wip`, including
  with a rogue pre-release tag present (tests).
- [x] (cancelled, Q7) With a release in flight, only the DESIGN.md section 6 allowlist for
  the recorded version passes the outward gate; every other tag/publish
  verb is denied (tests).
- [x] (cancelled, Q7) A human `/release`, run through RELEASING.md Steps 13-15 as written,
  passes the outward gate unchanged (test).
- [ ] `release_call.enabled: true` no longer needs a ruleset file (test). Open:
  delivered by Task 1.1d. The Task 0.4 marker part is cancelled by the Q7
  ruling (the autonomous route is cancelled).
- [x] (cancelled, Q7) A human `/release` behaves as today for the human (test).
- [ ] Release-bound items recorded in the pending-release holding area
  (`CLAUDE/UPGRADES/UNRELEASED/release-notes/` and
  `CLAUDE/UPGRADES/UNRELEASED/config-changes/`).

## Delivery & Milestones

- Design revisions 1-3 (cited human approval), two reviews (PR 316).
- Revision 4 after the owner's Q25 ruling; third review.
- Revision 5: GitHub tag ruleset as the boundary (Task 1.1 merged, PR 345).
- Revision 6 (2026-12-03): re-scoped to the owner's Q30 ruling; Tasks 0.1,
  1.3 and 2.1 dropped, 2.2-2.5 re-scoped, Task 1.1d added.
- Next: Task 1.1d, then Tasks 1.1a-c, 1.2, 1.4-1.7 and 0.4, one PR each.
- Q7 (2026-12-09): agent route cancelled; only Task 1.1d remains. Urgent-release follow-up: GitHub issue #585.
