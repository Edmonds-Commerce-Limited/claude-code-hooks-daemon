# Plan 00643 design, revision 5 (final): a verified coordinator calls minor and patch releases

Status: **final design record. Nothing is built.** Three independent reviews
shaped it (JOURNAL/); each found a narrower edge, so this revision makes the
feature **safe by construction** and stops iterating on the design:
implementation is reviewed per code PR. Revisions 1-3 (a cited human
approval) are in [DESIGN-v3.md](DESIGN-v3.md).

**Safe by construction** means:

- The coordinator route ships **disabled**.
- It can be enabled only when the **GitHub `v*` tag ruleset**, written as
  code in this repository, is live on GitHub (section 6). GitHub is the real
  boundary: whatever a local agent does, no `v*` tag can exist unless the
  ruleset's tag workflow created it after its own checks.
- It can be enabled only when every agent-inducible fail-open forwarder
  state is closed (section 7).
- The local hooks (state gate, verb classifier, re-verification) are defence
  in depth and early, well-explained refusals, not the boundary.

## 1. The owner's ruling (Q25)

Verified human line from the owner in the questions room, event
`$RKEjfTxHtEhp6HReahVIAuEd8wTxzEOEoPIhmUbuTOc`, relayed by the coordinator
(the decision is the owner's; the relay is recorded, not trusted):

> A but really I want coordinator to be able to call in releases as
> required. Human gating releases that fix bugs is not what I want. minor and
> patch level releases coordinator should be able to call it ... Hooks
> daemon itself is responsible for checking and making sure the code is safe
> and high quality - the release is just a life cycle trigger

- A **minor or patch** release may be called by the team's **verified
  coordinator**. No human message is needed.
- A **major** release stays human-only.
- The quality gate is the daemon's own QA, CI and review (RELEASING.md Steps
  6, 8-13, unchanged and blocking). The call is a lifecycle trigger.
- The design prevents a release called by anything OTHER than the verified
  coordinator: a worker seat, a sub-agent, a file write, a forged envelope,
  a replay, a tag pushed around the hooks.

### Invariants this ruling amends

- Plan 00631 `utils/team_role_gate.py`: "A role only ever ADDS conduct ...
  no handler can use a detected role to relax an existing guard."
- Plan 00634 Non-Goals: "Treating a peer message or a role as approval".

Narrowed for ONE act, starting a minor or patch release, on the **verified
sender's role from the homeserver roster**, never this session's own role or
a role named in text. The wording change lands in the same PR as Phase 2
(Task 2.5), not before.

## 2. The call

The coordinator posts in the team's **questions room**:

```text
RELEASE CALL <repo> <X.Y.Z> AT <12-hex origin/main sha>
```

There is no `HOTFIX` or `ACCEPT-WIP` form (section 9). The releasing session
runs `/release <X.Y.Z> team=<team> call=<$event-id>`; `invoke.sh` prints the
prompt (not a security boundary), whose Stage 0 is
`bin/hooks-daemon release-start <X.Y.Z> --team <T> --call <$id>`. Only exact
equality (whitespace-trimmed) to the line the daemon builds counts.

## 3. What is verified (the call)

`utils/release_call.py`, on 00634's runner, `parse_cite` and refusal style.
Fixed reasons; none built from answer content.

| #   | Check                                                                                                                                                                                                                                                                               | Refusal                                                     |
| --- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------- |
| 1   | **Enabled**: `release_call.enabled` (write-protected config, default false) AND the ruleset proof passes NOW (section 6) AND Task 0.4's closure marker is present (section 7).                                                                                                      | `release_call_disabled`, `ruleset_missing`                  |
| 2   | **Caller identity from the PreToolUse hook input** of the Bash call that ran `release-start`, never from the CLI or its environment (section 4): main thread (no `agent_id`), session holds a seat in the cited team.                                                               | `caller_unbound`, `subagent`, `no_team_seat`, `wrong_team`  |
| 3   | **Team pinned**: the cited team is in `release_call.teams` (write-protected config). No team-to-repo binding otherwise.                                                                                                                                                             | `team_not_allowed`                                          |
| 4   | `teamchat verify <id> --room questions`: one record on contract, naming this team and id. Bus down, missing or untrusted kit, timeout, rate limit, off-contract exit, malformed answer: refuse.                                                                                     | `verify_*`, `answer_unreadable`, `answer_mismatch`          |
| 5   | Room is `questions`.                                                                                                                                                                                                                                                                | `not_questions_room`                                        |
| 6   | **Sender is the team's coordinator in the VERIFIED roster** (homeserver-held, never from text). Declared coordinator only, or duty coordinator too: O-C.                                                                                                                            | `sender_not_coordinator`, `roster_unreadable`               |
| 7   | Age within `release_call.window_seconds` (O3, proposed 14400); not future-dated beyond `FUTURE_SKEW_MS`.                                                                                                                                                                            | `call_out_of_window`                                        |
| 8   | `git fetch origin` succeeds; the line's sha is `origin/main` now (local `main` ignored).                                                                                                                                                                                            | `scope_unreadable`, `scope_moved`                           |
| 9   | Text equals the line built from repo, version and that sha.                                                                                                                                                                                                                         | `call_mismatch`                                             |
| 10  | **Version class, from tags only**: baseline = the semver MAXIMUM over `origin` tags matching exactly `^v(0\|[1-9]\d*)\.(0\|[1-9]\d*)\.(0\|[1-9]\d*)$` (pre-release, build or rogue tags such as `v4.0.0-rc` are ignored). Version must be baseline patch+1 or minor+1 with patch 0. | `version_not_minor_or_patch`, `version_unreadable`          |
| 11  | Version free: no such tag on `origin`, no GitHub release of that name.                                                                                                                                                                                                              | `version_already_released`                                  |
| 12  | Clean slate, checked in process (`core/release_slate.py`, never with accept).                                                                                                                                                                                                       | `slate_not_clean`, `slate_unreadable`                       |
| 13  | No release in flight in any worktree; single use under the common-dir flock: no record for `(team, id)` or `(repo, X.Y.Z)`.                                                                                                                                                         | `release_in_flight`, `call_already_used`, `version_claimed` |

**Contract dependency (Task 0.1)**: today `parse_verify_answer` refuses
`human: false`, the answer has no role, and `VerifiedLine` drops `text`.
Checks 4-6 and 9 need `verify` on a seat's line with its `text`, and a
verified roster lookup of the sender's role. Without it, Phase 2 is not
built.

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
   (route, team, call event id, sender, `sent_ms`, `origin_main_sha`,
   version class, caller session, created-at) and `untracked/release-state.json`
   with today's fields plus `"authorisation": {"route", "record", "call_event_id"}`.

`release_state_gate` (PreToolUse, block, handler error denies): no agent
Write/Edit/Bash write creates the state file or touches the common-dir
records or ledger; progress-only edits (`last_completed_step`, `ci`,
`notes`) allowed; `rm` of the state file allowed (abort, Step 15).
Interpreter writes can evade it; the GitHub boundary and the tag-time
re-verification do not depend on it.

## 5. Single use across worktrees and clones

Records and ledger in the git COMMON dir, every read-check-write under an
exclusive `fcntl.flock` (bounded wait, refuse on timeout). One record per
`(repo, X.Y.Z)`; an abort keeps it until `release-start --abort <X.Y.Z>`
(through the same hook binding). Across clones, checks 10-11 against
`origin`, repeated at tag time and by the GitHub tag workflow, stop a second
clone.

## 6. The real boundary: GitHub tag ruleset as code (review 3 F1)

A local denylist cannot be complete (curl to `api.github.com`, a bare
`git push origin vX.Y.Z`, `push.followTags` config or a `refs/tags/*`
refspec then a plain push, git or gh aliases, wrapper scripts, `make`). A
`v*` tag push alone starts `release-assets.yml` (`tags: ["v*"]`,
`contents: write`). So:

- **Ruleset as code**: `.github/rulesets/release-tags.json` (a `v*` tag
  ruleset: creation, update and deletion restricted; the only bypass actor
  is the `release-tag` workflow's GitHub App or Actions identity; no
  human-account or agent-credential bypass) and a `scripts/github/apply_rulesets.py`
  a repository admin runs. Reviewed like any code.
- **`release-tag.yml`** creates the tag, on `workflow_dispatch` with the
  version. It re-checks on GitHub what GitHub can see: the commit is the
  merge of a merged release PR into `main`, its first parent's CI was green,
  the diff touches only release files (F5), the version class against the
  strict-semver maximum tag (check 10; a major requires a protected
  `release-major` environment with the owner as required reviewer), and the
  tag does not exist. Only then does it push the tag, which starts
  `release-assets.yml` as today.
- **Ruleset proof** (check 1, and at load of `enabled: true`): the IaC file
  exists, and `gh api repos/{owner}/{repo}/rulesets` returns an active ruleset
  whose conditions, rules and bypass actors equal the file's; and the
  session's GitHub credential is not a bypass actor and not a repository
  admin (`gh api repos/{owner}/{repo}` `permissions.admin` false). Any
  mismatch or unreadable answer refuses. The check runs at every
  `release-start` and at tag time, not once.

The local `release_outward_gate` stays as defence in depth: deny by default
for tag/publish verbs (`git tag` create, `git push` naming a tag,
`refs/tags/`, `--tags`, `--follow-tags`, `--mirror`; `gh release` writes,
`gh workflow run`, `gh api` writes to `git/refs`, `releases`,
`actions/workflows`; `curl`/`wget` to `api.github.com`; `git config` setting
`push.followTags` or a `remote.*.push` tag refspec; `git`/`gh` alias
definitions; interpreters and `bash x.sh`/`make` are treated as opaque and
denied while a tag is due). With a release in flight it allows only
`gh workflow run release-tag.yml` with the recorded version, after
re-verifying the call (checks 4-6, 9) against the homeserver and checks
10-11 against `origin`.

## 7. Fail-open forwarder states: closed before enable (review 3 F6)

Confirmed in `.claude/init.sh` (the condition guarding `_pretooluse_deny`):
in states CI enforced, repo unconfigured, venv missing, not installed and
version mismatch, PreToolUse is fail-OPEN and every local gate is off.
`VENV_MISSING` can be induced by changing the venv location (`init.sh`, venv
resolution). Task 0.4 is a **blocking prerequisite of enable**, with one
test per state: for each, either the inducing act is denied, or the
forwarder denies the release paths (`release-start`, tag/publish verbs,
state-file writes) in that state. Its completion is recorded as a
write-protected marker check 1 reads. The GitHub boundary (section 6) holds
even if a state is missed.

`hooks-daemon stop` and killing the daemon are denied while a release is in
flight in any worktree.

## 8. Protected configuration (review 3 F7)

`release_call.enabled`, `teams`, `window_seconds`, the Task 0.4 marker, the
IaC ruleset file and these handlers' source are added to
`write_protected_paths` in **Phase 1**, before any of them can matter. A
human changes them.

## 9. Who may do what

| Act                                 | Verified coordinator call                                                                                                                                      | Human                              |
| ----------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------- |
| Patch or minor release              | Yes                                                                                                                                                            | Yes                                |
| Major release                       | **No**                                                                                                                                                         | Yes (and `release-major` reviewer) |
| `hotfix`                            | **No** (proposed, O-H): it implies `accept-wip` (RELEASING.md Hotfix fast path runs `release-slate-check --accept` at Step 1a) and a human-listed review range | Yes                                |
| `accept-wip`                        | **No** (O-W)                                                                                                                                                   | Yes                                |
| Abort (delete state, failed gate)   | Agent may, as today                                                                                                                                            | Yes                                |
| Re-call after an abort              | New call event + `release-start --abort`                                                                                                                       | Yes                                |
| Withdraw a published release or tag | **No**                                                                                                                                                         | Yes, only on explicit instruction  |

## 10. Risk register

| #   | Threat                                                    | Why it fails                                                                                                                          |
| --- | --------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------- |
| R1  | Worker seat or sub-agent calls a release                  | Check 6 (verified roster role); check 2 from the hook input, not the CLI.                                                             |
| R2  | Relay text or forged envelope                             | Never an input; only `teamchat verify`.                                                                                               |
| R3  | Agent writes the state file or records                    | `release_state_gate`; regardless, no tag without the GitHub workflow's own checks.                                                    |
| R4  | Replay: same version, another worktree or clone           | Common-dir flock; version freeness on `origin` locally and in `release-tag.yml`.                                                      |
| R5  | Call reused after more work lands                         | Checks 8-9 and the workflow's first-parent and diff checks.                                                                           |
| R6  | Major smuggled as minor or patch, incl. via a rogue tag   | Strict-semver maximum baseline (check 10), repeated in `release-tag.yml`; major needs the protected environment.                      |
| R7  | Tag pushed around the hooks (curl, alias, script, config) | Ruleset: only the workflow identity can create `v*` tags.                                                                             |
| R8  | Agent credential can bypass or edit the ruleset           | Ruleset proof refuses if the credential is a bypass actor or admin.                                                                   |
| R9  | Fail-open forwarder state                                 | Closed before enable (Task 0.4); the GitHub boundary still holds.                                                                     |
| R10 | Gate config edited                                        | Write-protected in Phase 1; ruleset proof is live, not config.                                                                        |
| R11 | Unlisted team's coordinator calls a release               | Check 3.                                                                                                                              |
| R12 | Compromised or mistaken coordinator                       | **Accepted by the owner's ruling** for minor/patch; bounded by no major, the pipeline's blocking gates, F5, single use, audit record. |
| R13 | Roster changed so an agent is listed coordinator          | Task 0.1: roster homeserver-held and not writable by an agent seat.                                                                   |

## 11. Implementation order

Every Phase 1 unit ships behind the disabled flag and is useful on its own
(it hardens today's human release too). Each code PR gets its own review.

1. **Phase 1** (no teamchat contract): see PLAN.md, ordered.
2. **Phase 2** (after Task 0.1): the coordinator call, the hook binding for
   `--call`, tag-time re-verification, `invoke.sh`/SKILL.md/RELEASING.md,
   and the 00631/00634 wording change, in one PR.
3. **Enable**: a human sets `release_call.enabled: true` after Task 0.4 and
   the ruleset are live; config load and every `release-start` re-check both.

## 12. Tests (each PR writes its tests first)

Fakes for verifier, roster, clock, git (fetch failure, tag lists), GitHub
API, slate and transcript; no real bus or GitHub.

- Version class: patch and minor pass; major, skip, downgrade, `A.(B+1).1`
  refuse; with `v4.0.0-rc`, `v9.9.9-beta`, `vfoo`, `v3.80` present the
  baseline is unchanged; unreadable tags refuse.
- Caller binding: matching hook binding passes once; no binding, a sub-agent
  hook input, a wrapped or chained command, a second use, an expired binding:
  refuse.
- Ruleset proof: file absent, ruleset absent, inactive, different bypass
  actors, credential is bypass actor, credential is admin, API error: refuse.
- Teams: unlisted team refuses.
- Fail-open states: one test per state (Task 0.4).
- Call checks 4-13, forgery, replay and relay-text suites as revision 4.
- Verbs: the revision 4 suite plus `curl -X POST https://api.github.com/...`,
  `git push origin v1.2.3`, `git config push.followTags true`,
  `git config alias.t tag`, `bash release.sh`, `make tag`: verbs, denied.
- `release-tag.yml`: workflow tests (act or a scripted dry run) for parent,
  diff scope, class, existing tag, major without environment approval.
- Human route: real captured records (Task 0.5): typed `/release` passes;
  Skill-tool `/release` and a teammate delivery refuse.
