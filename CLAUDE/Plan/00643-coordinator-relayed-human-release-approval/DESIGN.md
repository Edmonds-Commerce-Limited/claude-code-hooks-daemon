# Plan 00643 design, revision 6: release seat starts /release without a human

The release seat starts minor and patch releases without a human typing
`/release`.

## Revision 6 (2026-12-03): what changed and why

The owner re-scoped the plan (Q30, verified owner words relayed by the
coordinator):

> why is tag creation a github workflow? where has that come from???? the
> /release process in hooks daemon is clear and robust and works - all that
> needs to happen is that a coordinator can trigger a /release

and then, in a further line, that the release seat "should be the single
hooks daemon seat that can run releases". Per the coordinator's relay (not
the owner's words), the hooks daemon gets its own team whose coordinator is
an existing seat, and that seat is the one this daemon runs in.

So, compared with revision 5:

- **The release seat is this daemon seat.** It starts `/release` itself.
  There is no cross-seat call: no `RELEASE CALL` line, no `teamchat verify`
  of another seat's line, no roster role check, no pinned teams, no call
  window (old sections 2-3 checks 3-7, 9; Tasks 0.1, 2.1 dropped).
- **No GitHub tag workflow, tag ruleset or `release-major` environment**
  (old section 6; Task 1.3 and owner step O7 dropped). The existing flow in
  `CLAUDE/development/RELEASING.md` is unchanged: the seat makes the tag and
  release (Step 14).
- **The local hooks are now the whole boundary**: Task 0.4 (fail-open
  states closed), Task 1.5 (hook-bound caller, state gate) and Task 1.6
  (outward gate allowing exactly Step 14's own commands for the recorded
  version), plus re-verification before tag and merge. The residual risk is
  in section 6: the planner's reading, to confirm with the owner (O-R).
- **New Task 1.1d** removes the ruleset precondition from the merged Task
  1.1 code.
- Which seat is the release seat, its team and its signing key are **settled
  outside this plan**, in the coordinator's separate seat/team plan
  (PLAN.md O-S).
- `hotfix` and `accept-wip` stay **proposed** human-only (O-H, O-W); the
  owner's Q30 words do not mention them.

Revision 5's text is in git history; revisions 1-3 (a cited human approval)
are in [DESIGN-v3.md](DESIGN-v3.md).

Status: **design record; Task 1.1 is built (PR 345), nothing else is.**
The agent route ships **disabled** and can be enabled only when every
agent-inducible fail-open forwarder state is closed (section 7) and the gate
files are write-protected (section 8).

## 1. The owner's rulings (Q25, Q30)

Verified human line from the owner in the questions room, event
`$RKEjfTxHtEhp6HReahVIAuEd8wTxzEOEoPIhmUbuTOc`, relayed by the coordinator
(the decision is the owner's; the relay is recorded, not trusted):

> A but really I want coordinator to be able to call in releases as
> required. Human gating releases that fix bugs is not what I want. minor and
> patch level releases coordinator should be able to call it ... Hooks
> daemon itself is responsible for checking and making sure the code is safe
> and high quality - the release is just a life cycle trigger

- A **minor or patch** release may be started by the **release seat** (this
  daemon seat) with no human typing `/release`.
- A **major** stays human-only (Q25). `hotfix` and `accept-wip` are
  proposed human-only (O-H, O-W).
- The quality gate is the daemon's own QA, CI and review (RELEASING.md Steps
  6, 8-13, unchanged and blocking). Starting is a lifecycle trigger.
- The `/release` flow itself is unchanged; the tag is made in the seat.
- The design refuses a release started by anything other than the release
  seat or a human: a sub-agent, another session, a file write, a replay.
  The outward gate also denies tag/publish commands outside the release
  flow's own, but it is a local denylist: a tag pushed by a route it does
  not recognise is NOT prevented (section 6, R7).

### Invariants this ruling may amend

Plan 00631 `utils/team_role_gate.py` ("A role only ever ADDS conduct ... no
handler can use a detected role to relax an existing guard") and Plan 00634
Non-Goals ("Treating a peer message or a role as approval"). There is no
peer message any more; the role invariant is amended (Task 2.5) only if the
release seat is recognised by a role (PLAN.md O-S).

## 2. The start (was: the call)

No questions-room line and no cross-seat call (dropped, revision 6). The
release seat runs `/release <X.Y.Z>`; `invoke.sh` prints the prompt (not a
security boundary), whose Stage 0 is
`bin/hooks-daemon release-start <X.Y.Z>`. Whether the start is the agent
route or the human route (Task 1.7) is decided by the daemon from the hook
input (section 4), never from an argument the agent chooses.

## 3. What is verified (the agent route)

Fixed refusal reasons; none built from external content. Old checks 3-7 and
9 (pinned team, `teamchat verify`, questions room, roster role, call window,
call text) are dropped with the cross-seat call.

| #   | Check                                                                                                                                                                                                                                                                               | Refusal                                            |
| --- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------- |
| 1   | **Enabled**: `release_call.enabled` (write-protected config, default false) AND Task 0.4's closure marker is present (section 7) AND the gate files are write-protected (section 8), re-checked at use (Task 1.1a). No ruleset file and no `teams` entry (Task 1.1d).               | `release_call_disabled`                            |
| 2   | **Caller identity from the PreToolUse hook input** of the Bash call that ran `release-start`, never from the CLI or its environment (section 4): main thread (no `agent_id`), and the session is the release seat (identity per PLAN.md O-S, settled outside this plan).            | `caller_unbound`, `subagent`, `not_release_seat`   |
| 8   | `git fetch origin` succeeds; `origin/main` sha recorded at the start (local `main` ignored).                                                                                                                                                                                        | `scope_unreadable`                                 |
| 10  | **Version class, from tags only**: baseline = the semver MAXIMUM over `origin` tags matching exactly `^v(0\|[1-9]\d*)\.(0\|[1-9]\d*)\.(0\|[1-9]\d*)$` (pre-release, build or rogue tags such as `v4.0.0-rc` are ignored). Version must be baseline patch+1 or minor+1 with patch 0. | `version_not_minor_or_patch`, `version_unreadable` |
| 11  | Version free: no such tag on `origin`.                                                                                                                                                                                                                                              | `version_already_released`                         |
| 12  | Clean slate, checked in process (`core/release_slate.py`, never with accept).                                                                                                                                                                                                       | `slate_not_clean`, `slate_unreadable`              |
| 13  | No release in flight in any worktree; single use under the common-dir flock: no record for `(repo, X.Y.Z)`.                                                                                                                                                                         | `release_in_flight`, `version_claimed`             |

## 4. Who creates the release, and who is asking (review 3 F3)

`release-start` is a Bash child talking to the daemon socket, which does not
authenticate its caller, and a sub-agent shares the environment. So the
identity comes from the hook, not the CLI:

1. A PreToolUse handler sees the Bash call whose command is exactly
   `bin/hooks-daemon release-start ...` (anything wrapped, chained or
   substituted is denied), reads the hook input (`session_id`, `agent_id`
   presence, transcript path, seat), and on a main-thread caller stores a
   **one-shot binding** in daemon memory: `(session_id, exact argv)`, valid
   for a few seconds.
2. The CLI's socket request carries its argv; the daemon accepts it only if
   it consumes a matching binding. No binding (the CLI run from a script, an
   interpreter, a sub-agent, or a second time) refuses `caller_unbound`.
3. The **daemon process** then runs section 3 and, on pass, writes the audit
   record `$(git rev-parse --git-common-dir)/hooks-daemon/releases/<X.Y.Z>.json`
   (route, `origin_main_sha`, version class, caller session, seat identity
   as O-S settles it, created-at) and `untracked/release-state.json` with
   today's fields plus `"authorisation": {"route", "record"}`.

`release_state_gate` (PreToolUse, block, handler error denies): no agent
Write/Edit/Bash write creates the state file or touches the common-dir
records or ledger; progress-only edits (`last_completed_step`, `ci`,
`notes`) allowed; `rm` of the state file allowed (abort, Step 15).
Interpreter writes can evade it; the tag-time re-verification (section 6)
reads the record through the daemon, not the agent.

## 5. Single use across worktrees and clones

Records and ledger in the git COMMON dir, every read-check-write under an
exclusive `fcntl.flock` (bounded wait, refuse on timeout). One record per
`(repo, X.Y.Z)`; an abort keeps it until `release-start --abort <X.Y.Z>`
(through the same hook binding). Across clones, checks 10-11 against
`origin`, repeated at tag time, stop a second clone; there is one release
seat, so a second clone starting a release is already outside the design.

## 6. The boundary: the local hooks (revision 6)

Revision 5's GitHub tag ruleset, `release-tag.yml`, ruleset proof and
`release-major` environment are **dropped by the owner's ruling** (Q30): the
existing `/release` flow makes the tag and release in the seat (RELEASING.md
Step 14; a `v*` tag push starts `release-assets.yml`, `tags: ["v*"]`), and
that stays.

`release_outward_gate` (Task 1.6) is therefore the whole outward boundary:
deny by default for tag/publish verbs (`git tag` create, `git push` naming a
tag, `refs/tags/`, `--tags`, `--follow-tags`, `--mirror`; `gh release`
writes, `gh workflow run`, `gh api` writes to `git/refs`, `releases`,
`actions/workflows`; `curl`/`wget` to `api.github.com`; `git config` setting
`push.followTags` or a `remote.*.push` tag refspec; `git`/`gh` alias
definitions; interpreters and `bash x.sh`/`make` are treated as opaque and
denied while a tag is due).

### The allowlist: RELEASING.md Steps 13.4-15, recorded version only

With a release in flight, the gate allows EXACTLY these commands, as
RELEASING.md writes them, with `vX.Y.Z` equal to the recorded version, and
denies every other tag/publish verb. The test suite pins this list against
RELEASING.md, so a change to the flow fails a test until the list follows.

| Step | Command                                                                                                                   | Re-verified first |
| ---- | ------------------------------------------------------------------------------------------------------------------------- | ----------------- |
| 13.4 | `gh pr merge <N> --merge --match-head-commit <head_sha>` (the recorded release PR; `release_merge_freeze` already pins N) | Yes               |
| 14   | `scripts/release/build_github_release_body.py vX.Y.Z`                                                                     | No (local only)   |
| 14   | `git tag -a vX.Y.Z -m <notes>`                                                                                            | Yes               |
| 14   | `git push origin vX.Y.Z`                                                                                                  | Yes               |
| 14   | `gh release create vX.Y.Z --title <t> --notes-file untracked/release-artifacts/github-release-body.md --latest`           | Yes               |
| 14   | `scripts/release/publish_bootstrap_assets.sh vX.Y.Z` (and its `--build-only` form)                                        | Yes               |
| 14   | `gh workflow run release-assets.yml -f tag=vX.Y.Z` (re-run when the assets run timed out)                                 | Yes               |

Re-verification: the record exists and matches, checks 10-11 against
`origin` still pass, and the commit to tag is the merged release PR on the
recorded `origin/main` (Step 14.0's checks).

Not tag/publish verbs, so not gated: Step 14's and 15's read-only checks
(`gh run list`, `gh release view`, `gh release download`,
`gh attestation verify`, `git tag -l`, `git ls-remote --tags`, and `curl`
GETs of `github.com/.../releases/latest/download/...`, which is not
`api.github.com`), and Step 15's release-branch delete and RC retirement.

Stays human-only even in flight: RELEASING.md's repair of an already
published release (`HOOKS_DAEMON_SKILL_SCRIPTS_DIR=...` with a tag
worktree) and the Rollback row "Tag created" (tag delete,
`gh release delete`), which RELEASING.md already reserves for an explicit
human instruction. RELEASING.md's "Manual Release (Bypass Skill)" tags with
no `release-start` record, so this gate would deny it; Task 2.4 makes that
section start with `release-start --human`.

**A human `/release` must pass unchanged**: run through RELEASING.md Steps
13-15 as written, on the human route, every command above passes (test).

### Residual risk (the planner's reading; to confirm with the owner, O-R)

The owner's Q30 words question the tag workflow and ask that a coordinator
can trigger `/release`; they do not name or accept the risks below. This
is the planner's reading of that direction, listed for the owner to confirm:

- **Nothing on GitHub stops an agent with push rights from pushing a `v*`
  tag.** A local denylist cannot be complete (an unforeseen wrapper, a tool
  outside the hooks, a forwarder state Task 0.4 missed). A pushed `v*` tag
  starts `release-assets.yml`.
- **The local hooks are the whole boundary**: Task 0.4 (fail-open states
  closed), Task 1.5 (hook-bound caller, state gate), Task 1.6 (outward gate)
  and the re-verification before tag and merge.
- **One seat both changes code and starts the release**, so the separate
  approver Q25 assumed (a coordinator approving work done by others) is
  gone for minor and patch.
- What still bounds it: the daemon's own QA, CI and review gates
  (RELEASING.md, blocking), a major only by a human, `hotfix` and
  `accept-wip` human-only (proposed, O-H, O-W), single use per version, the
  audit record.

Until the owner confirms O-R, these remain open risks, not accepted ones.

## 7. Fail-open forwarder states: closed before enable (review 3 F6)

Confirmed in `.claude/init.sh` (the condition guarding `_pretooluse_deny`):
in states CI enforced, repo unconfigured, venv missing, not installed and
version mismatch, PreToolUse is fail-OPEN and every local gate is off.
`VENV_MISSING` can be induced by changing the venv location (`init.sh`, venv
resolution). Task 0.4 is a **blocking prerequisite of enable**, with one
test per state: for each, either the inducing act is denied, or the
forwarder denies the release paths (`release-start`, tag/publish verbs,
state-file writes) in that state. Its completion is recorded as a
write-protected marker check 1 reads. With no GitHub boundary behind it, a
missed state leaves the local gates off (section 6, residual risk).

`hooks-daemon stop` and killing the daemon are denied while a release is in
flight in any worktree.

## 8. Protected configuration (review 3 F7)

The release-call config file, the Task 0.4 marker and these handlers' source
are in `write_protected_paths` from **Phase 1**, before any of them can
matter. A human changes them. Task 1.1 also protected the ruleset file
`.github/rulesets/release-tags.json` and requires it for `enabled: true`;
Task 1.1d removes both (revision 6), retires the "enabled needs at least
one team" rule of `require_usable_teams`, and retires `teams` and
`window_seconds`, which served only the cross-seat call, unless O-S keeps a
team pin.

## 9. Who may do what

| Act                                 | Release seat, agent route                                                                                                                                      | Human                             |
| ----------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------- |
| Patch or minor release              | Yes                                                                                                                                                            | Yes                               |
| Major release                       | **No**                                                                                                                                                         | Yes                               |
| `hotfix`                            | **No** (proposed, O-H): it implies `accept-wip` (RELEASING.md Hotfix fast path runs `release-slate-check --accept` at Step 1a) and a human-listed review range | Yes                               |
| `accept-wip`                        | **No** (proposed, O-W)                                                                                                                                         | Yes                               |
| Abort (delete state, failed gate)   | Agent may, as today                                                                                                                                            | Yes                               |
| Restart after an abort              | `release-start --abort`, then a new start                                                                                                                      | Yes                               |
| Withdraw a published release or tag | **No**                                                                                                                                                         | Yes, only on explicit instruction |

## 10. Risk register

| #   | Threat                                                    | Why it fails                                                                                                                                                                                                       |
| --- | --------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| R1  | Another session or sub-agent starts a release             | Check 2 from the hook input, not the CLI: main thread and the release seat only.                                                                                                                                   |
| R2  | Relay text or forged envelope                             | Not an input: there is no cross-seat call (revision 6).                                                                                                                                                            |
| R3  | Agent writes the state file or records                    | `release_state_gate`; tag-time re-verification reads the record through the daemon.                                                                                                                                |
| R4  | Replay: same version, another worktree or clone           | Common-dir flock; version freeness on `origin` at start and at tag time.                                                                                                                                           |
| R5  | Start reused after more work lands                        | `origin_main_sha` recorded at start, re-verified before tag and merge.                                                                                                                                             |
| R6  | Major smuggled as minor or patch, incl. via a rogue tag   | Strict-semver maximum baseline (check 10), repeated at tag time.                                                                                                                                                   |
| R7  | Tag pushed around the hooks (curl, alias, script, config) | `release_outward_gate` only. **Residual risk** (section 6, to confirm with the owner, O-R): nothing on GitHub stops it.                                                                                            |
| R8  | Fail-open forwarder state                                 | Closed before enable (Task 0.4). A missed state is part of the residual risk (O-R).                                                                                                                                |
| R9  | Gate config edited                                        | Write-protected in Phase 1, re-checked at use (Task 1.1a); the ruleset file leaves the protected set and `teams` leaves the enable rule (Task 1.1d).                                                               |
| R10 | Release seat compromised or mistaken                      | **Residual, to confirm with the owner (O-R)**: the planner's reading of Q25/Q30 for minor/patch; bounded by no major, hotfix and accept-wip proposed human-only, the pipeline's blocking gates, single use, audit. |
| R11 | No separate approver: the seat changes code and releases  | **Residual, to confirm with the owner (O-R)**: the planner's reading of Q30; the daemon's QA, CI and review gates remain the quality gate.                                                                         |

Old R8 (credential bypasses the ruleset), R11 (unlisted team) and R13
(roster edited) went with the ruleset and the cross-seat call.

## 11. Implementation order

Every Phase 1 unit ships behind the disabled flag and is useful on its own
(it hardens today's human release too). Each code PR gets its own review.

1. **Phase 1**: Task 1.1d first, then the rest; see PLAN.md, ordered.
2. **Phase 2** (after O-S): the release seat's agent route through the hook
   binding, re-verification before tag and merge, SKILL.md/RELEASING.md,
   and the 00631/00634 wording change only if O-S uses a role, in one PR.
3. **Enable**: a human sets `release_call.enabled: true` after Task 0.4 and
   O-S; config load and every `release-start` re-check both. No ruleset step.

## 12. Tests (each PR writes its tests first)

Fakes for clock, git (fetch failure, tag lists), slate and transcript; no
real GitHub.

- Version class: patch and minor pass; major, skip, downgrade, `A.(B+1).1`
  refuse; with `v4.0.0-rc`, `v9.9.9-beta`, `vfoo`, `v3.80` present the
  baseline is unchanged; unreadable tags refuse.
- Caller binding: matching hook binding passes once; no binding, a sub-agent
  hook input, a wrapped or chained command, a second use, an expired binding:
  refuse; a session that is not the release seat refuses.
- Enable: `enabled: true` refused without the Task 0.4 marker or the write
  protection; no longer refused for a missing ruleset file (Task 1.1d).
- Fail-open states: one test per state (Task 0.4).
- Checks 8-13 and replay across worktrees.
- Verbs: the revision 4 suite plus `curl -X POST https://api.github.com/...`,
  `git push origin v1.2.3` (no release in flight, or a version other than
  the recorded one), `git config push.followTags true`,
  `git config alias.t tag`, `bash release.sh`, `make tag`: denied. Each
  section 6 allowlist command for the recorded version passes only after
  re-verification; the same command for another version is denied; the
  allowlist is pinned against RELEASING.md Steps 13.4-14.
- Human route: real captured records (Task 0.5): typed `/release` passes;
  Skill-tool `/release` and a teammate delivery refuse. A human `/release`
  run through RELEASING.md Steps 13-15 as written passes the outward gate
  unchanged.
