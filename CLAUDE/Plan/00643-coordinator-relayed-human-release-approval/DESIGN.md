# Plan 00643 design, revision 4: a verified coordinator calls minor and patch releases

Status: **design for a third independent security review. Nothing is
built.** Revisions 1-3 (a cited HUMAN approval) are kept in
[DESIGN-v3.md](DESIGN-v3.md); the two reviews that shaped them are in
[JOURNAL/](JOURNAL/). Revision 4 follows the owner's ruling and keeps every
protection the reviews asked for that stops a NON-coordinator agent forging
a release.

## 1. The owner's ruling (Q25)

Verified human line from the owner in the questions room, event
`$RKEjfTxHtEhp6HReahVIAuEd8wTxzEOEoPIhmUbuTOc`, relayed by the coordinator
(the decision is the owner's; the relay is recorded, not trusted):

> A but really I want coordinator to be able to call in releases as
> required. Human gating releases that fix bugs is not what I want. minor and
> patch level releases coordinator should be able to call it ... Hooks
> daemon itself is responsible for checking and making sure the code is safe
> and high quality - the release is just a life cycle trigger

What this changes:

- A **minor or patch** release may be called by the team's **verified
  coordinator**. No human message is needed.
- A **major** release stays human-only.
- The quality gate is the daemon's own QA, CI and review BEFORE merge and in
  the release pipeline (RELEASING.md Steps 6, 8-13, unchanged and still
  blocking). The release call is a lifecycle trigger, not the safety net, so
  revision 3's "human as the last check" designs are dropped.
- What the design still prevents: a release called by anything OTHER than
  the verified coordinator (a worker seat, a sub-agent, an agent writing
  files, a forged envelope, a replay).

### Invariants this ruling amends (stated, not hidden)

- Plan 00631 `utils/team_role_gate.py`: "A role only ever ADDS conduct ...
  no handler can use a detected role to relax an existing guard."
- Plan 00634 Non-Goals: "Treating a peer message or a role as approval".

This plan narrows both for ONE act: starting a minor or patch release. The
authority is the **verified sender's role from the team's roster on the
homeserver**, never this session's own role, never a role named in message
text. Every other use of a role stays additive-only. Task 0.2 amends the two
documents' wording to say so, so the exception is written where the rule is.

## 2. The call

The coordinator posts, in the team's **questions room** (audited, and the
room `teamchat verify` already judges):

```text
RELEASE CALL <repo> <X.Y.Z> AT <12-hex origin/main sha>
RELEASE CALL <repo> <X.Y.Z> AT <12-hex origin/main sha> HOTFIX     (only if O-H allows)
```

and tells the releasing session its event id. The releasing session (any
seat, or the coordinator itself) runs:

```text
/release <X.Y.Z> team=<team> call=<$event-id>
```

`invoke.sh` parses and prints the prompt (it is not a security boundary). The
prompt's Stage 0 is `bin/hooks-daemon release-start <X.Y.Z> --team <T> --call <$id>`, which asks the DAEMON to verify and create the release
(section 4). The agent never writes the authorisation.

Only exact equality (whitespace-trimmed) to the line the daemon builds from
the invocation counts.

## 3. What is verified (the call)

`utils/release_call.py`, on 00634's runner, `parse_cite` and refusal style.
Every failure refuses with a fixed reason; none is built from answer content.

| #   | Check                                                                                                                                                                                                                         | Refusal                                                     |
| --- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------- |
| 1   | Route enabled (`release_call.enabled`, default off) and Task 0.4's fail-open states closed (config validation refuses `enabled: true` until then).                                                                            | `release_call_disabled`                                     |
| 2   | Main thread; this session holds a seat in the cited team.                                                                                                                                                                     | `subagent`, `no_team_seat`, `wrong_team`                    |
| 3   | `teamchat verify <id> --room questions`: one record on contract, naming this team and id. Bus down, missing or untrusted kit, timeout, rate limit, off-contract exit, malformed answer: refuse.                               | `verify_*`, `answer_unreadable`, `answer_mismatch`          |
| 4   | Room is `questions`.                                                                                                                                                                                                          | `not_questions_room`                                        |
| 5   | **Sender is the team's coordinator in the VERIFIED roster** (homeserver-held, read through teamchat, never from message text). Declared coordinator only, or also a seat with duty coordinator: open decision O-C.            | `sender_not_coordinator`, `roster_unreadable`               |
| 6   | Age: `now - sent_ms <= window` (O3, open; proposed 4 h); not future-dated beyond `FUTURE_SKEW_MS`.                                                                                                                            | `call_out_of_window`                                        |
| 7   | `git fetch origin` succeeds; the sha in the line is `origin/main` now (local `main` is ignored).                                                                                                                              | `scope_unreadable`, `scope_moved`                           |
| 8   | Text equals the line built from repo, version and that sha (and `HOTFIX` only if invoked and allowed). One reason for any mismatch.                                                                                           | `call_mismatch`                                             |
| 9   | **Version class from the tags, never the message**: last `v*` tag on `origin` (`git ls-remote --tags`) is `A.B.C`; the version must be `A.B.(C+1)` (patch) or `A.(B+1).0` (minor). Anything else, including a major, refuses. | `version_not_minor_or_patch`, `version_unreadable`          |
| 10  | Version free: no such tag on `origin`, no GitHub release of that name.                                                                                                                                                        | `version_already_released`                                  |
| 11  | Clean slate, checked in process (`core/release_slate.py`, never with accept). accept-wip is human-only unless O-W says otherwise.                                                                                             | `slate_not_clean`, `slate_unreadable`                       |
| 12  | No release in flight in any worktree, and single use: under the common-dir lock (section 5), no record for `(team, id)` and none for `(repo, X.Y.Z)`.                                                                         | `release_in_flight`, `call_already_used`, `version_claimed` |

The relay text is never an input; only the invocation's version, team and
id, the repository, the config and what teamchat returns.

**Contract dependency (Task 0.1)**: today `parse_verify_answer` refuses
`human: false` and the answer carries no role, and `VerifiedLine` drops
`text`. Check 3-5 and 8 need: `verify` answering a seat's line with its
`text`, and a verified roster lookup of the sender's role in the team. If
teamchat cannot give the role from the homeserver, the call route is not
built.

## 4. Who creates the release (daemon, not agent)

`bin/hooks-daemon release-start` sends the request over the daemon socket.
The **daemon process** runs section 3 and, on pass, writes two things itself:

- the authorisation record,
  `$(git rev-parse --git-common-dir)/hooks-daemon/releases/<X.Y.Z>.json`:
  route, team, call event id, sender, `sent_ms`, `origin_main_sha`, version
  class, `hotfix` flag, created-at. This is the audit record.
- `untracked/release-state.json` with today's fields plus
  `"authorisation": {"route": "...", "record": "<X.Y.Z>", "call_event_id": "..."}`.

A new `release_state_gate` (PreToolUse, block, handler error denies):

- denies any Write, Edit or Bash write (redirects, `tee`, `cp`/`mv`/`install`/
  `ln`/`dd` onto) that CREATES `release-state.json` or touches the
  common-dir `releases/` or ledger files;
- on an existing state file, allows Write/Edit that changes only progress
  fields (`last_completed_step`, `ci`, `notes`); `authorisation`, `version`,
  `mode` changes deny;
- allows `rm` of the state file (the documented abort and Step 15 clean-up).

An interpreter write (`python -c`) can evade this; that is why section 6
re-verifies from the homeserver and the remote at tag and publish instead of
trusting either file.

## 5. Single use across worktrees and clones

- Ledger and authorisation records live in the git COMMON dir, shared by
  every worktree; each read-check-write holds an exclusive `fcntl.flock` on
  a sibling lock file (bounded wait, refuse on timeout). The in-process
  `threading.Lock` of 00634 is not enough.
- Single use per version: one record per `(repo, X.Y.Z)`; an abort keeps it,
  so re-calling the same version needs a new call event and the record
  cleared by `release-start --abort <X.Y.Z>` (daemon-run, logged).
- Across CLONES the ledger is not shared; checks 9-10, repeated at tag time
  against `origin`, are what stop a second clone.

## 6. Tag and publish: deny by default, re-verified

`release_outward_gate` (PreToolUse, block):

- **Verb classifier, deny by default** (review F4): a Bash command is a
  TAG/PUBLISH verb if it runs `git tag` (create), `git push` with a tag,
  `refs/tags/`, `--tags`, `--follow-tags` or `--mirror`; any `gh release`
  write, `gh workflow run`, or `gh api` with a write method or a `git/refs`,
  `releases` or `actions/workflows` path; or an interpreter (`python`,
  `node`, `perl`, `ruby`, `bash -c`, `sh -c`) whose program names `git`, `gh`
  or `api.github.com`. Unparseable and naming any of those: a verb. A verb
  with no release in flight is denied.
- **Re-verification** for a verb, from sources an agent cannot write:
  - route `call`: re-run section 3 checks 3-5 and 8 against the homeserver
    for the recorded event (not the window: it bounds the START); bus down
    stalls before the tag, which is safe and resumes later.
  - route `human` (major or human-called): the HOOK INPUT's own
    `transcript_path` and `session_id`, never a path from a file; the whole
    transcript scanned for the recorded prompt uuid (not a 1 MB tail); the
    record classified human-typed by the Task 0.5 classifier. Or, for a cited
    human event, revision 3's verify.
  - both: version class (check 9) and freeness (check 10) again against
    `origin`.
- **What is tagged** (F5): the tagged commit is the release PR's merge
  commit, its first parent is `origin_main_sha`, and its diff against that
  parent touches only release files (version files, `CHANGELOG.md`,
  `RELEASES/`, the `CLAUDE/UPGRADES/` moves). Otherwise deny.
- `release_merge_freeze` additionally applies the same re-verification to
  the release PR's own merge (Step 13).

## 7. The daemon down or off (R14)

- Unreachable daemon: the forwarder in `.claude/init.sh` denies PreToolUse
  by default (`_pretooluse_deny`), so a stop does not open the gates.
- But in named states (CI enforced, repo unconfigured, venv missing, not
  installed, version mismatch) the forwarder is fail-OPEN and every
  PreToolUse check is off. Task 0.4 closes each state an agent can induce
  (a guard on the inducing act, or the forwarder denying the release paths
  in that state). Until it is done the call route cannot be enabled
  (check 1).
- `hooks-daemon stop` and killing the daemon are denied while a release is
  in flight in any worktree.

## 8. The human route stays unchanged

A human typing `/release` (any form: version, bump type, `accept-wip`,
`hotfix`, and `major`) works as today. Stage 0 becomes the same
`release-start`, with `--human`, and the daemon checks the hook input's
transcript for a human-typed `/release` record with matching arguments. That
needs the human-prompt classifier fix (Task 0.5, the coordinator's separate
PR in progress): today `human_presence` rejects every slash-command record.
Until it lands, the human route keeps today's procedural rule and is not
gated.

A major version is human-only: by this route, or by a cited verified HUMAN
event (revision 3's design, kept as an option, not in this plan's first
phases).

## 9. Who may do what

| Act                                 | Verified coordinator call                | Human                             |
| ----------------------------------- | ---------------------------------------- | --------------------------------- |
| Patch or minor release              | Yes                                      | Yes                               |
| Major release                       | **No**                                   | Yes                               |
| `hotfix` (patch, fast path)         | Proposed yes (O-H, open)                 | Yes                               |
| `accept-wip` (over in-flight work)  | Proposed no (O-W, open)                  | Yes                               |
| Abort (delete state, failed gate)   | Agent may, as today (fail-safe)          | Yes                               |
| Re-call after an abort              | New call event + `release-start --abort` | Yes                               |
| Withdraw a published release or tag | **No**                                   | Yes, only on explicit instruction |

## 10. Risk register

| #   | Threat                                                    | Why it fails                                                                                                                                                                                                     |
| --- | --------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| R1  | Worker seat or sub-agent calls a release                  | Check 5: sender must be coordinator in the verified roster; check 2: main thread.                                                                                                                                |
| R2  | Relay text / forged envelope says "coordinator called it" | Never an input; only `teamchat verify` on the homeserver.                                                                                                                                                        |
| R3  | Agent writes the state file or records itself             | `release_state_gate`; an interpreter write is caught at tag/publish, which re-verify from homeserver and remote.                                                                                                 |
| R4  | Replay of a call: same version, another worktree or clone | Common-dir flock ledger; at tag, version freeness on `origin`.                                                                                                                                                   |
| R5  | A call reused after more work lands                       | Checks 7-8: the line names the `origin/main` sha; F5 parent check at tag.                                                                                                                                        |
| R6  | Major smuggled as minor/patch                             | Check 9 derives the class from tags on `origin`, repeated at tag.                                                                                                                                                |
| R7  | Extra commits in the tagged commit                        | Section 6: parent and diff scope.                                                                                                                                                                                |
| R8  | Tag or publish by a respelling                            | Section 6: deny-by-default verbs, interpreters included.                                                                                                                                                         |
| R9  | Daemon stopped or pushed fail-open                        | Section 7; precondition for enabling.                                                                                                                                                                            |
| R10 | Gate's own files edited (config, handlers, `init.sh`)     | Optional hardening: `write_protected_paths` for them, and the GitHub tag ruleset (section 11).                                                                                                                   |
| R11 | **Compromised or mistaken coordinator** calls a release   | **Accepted by the owner's ruling**: the coordinator is the authority for minor/patch. Bounded by: no major, the release pipeline's blocking QA/CI/review gates, F5 scope, single use, audit record of the event. |
| R12 | Roster changed so an agent is listed coordinator          | O-C and Task 0.1: the roster must be homeserver-held and not writable by an agent seat.                                                                                                                          |

## 11. Optional hardening: GitHub-side (no longer a prerequisite)

A `v*` tag ruleset (only the release identity may create tags) and a
protected environment on `release-assets`. If adopted, they are written as
code in this repository (settings as IaC, e.g. a ruleset JSON applied by a
reviewed script or workflow), never clicked by hand, so a review sees them.

## 12. Implementation order (what can be dispatched first)

1. **Phase 1, no teamchat contract needed** (hardens today's release too):
   deny-by-default tag/publish verb classifier with no-release-in-flight
   deny; `release_state_gate` blocking agent creation of the state file and
   records; common-dir flock ledger; `release-start` daemon command for the
   human route behind the Task 0.5 classifier (until then it records, not
   gates, the human route); F5 parent/diff check; version-class derivation
   from `origin` tags; `hooks-daemon stop` guard. Task 0.4 (R14) runs in
   parallel.
2. **Phase 2, after Task 0.1 confirms the contract**: the coordinator call
   (`utils/release_call.py`, `release-start --call`), re-verification at tag
   and publish, `invoke.sh`/SKILL.md/RELEASING.md updates, amended
   00631/00634 invariant wording.
3. **Phase 3, optional**: GitHub ruleset/environment as code.

## 13. Tests (each phase writes its tests first)

Fakes for verifier, roster, clock, git (including fetch failure and tag
lists), slate and transcript; no real bus.

- Call checks 1-12: one refusal test each; happy path writes exactly one
  record.
- Forgery: worker-seat sender, sub-agent, human-false-but-role-missing,
  another team, main room, role named only in the text, relay text claiming
  a call, forged envelope: all refuse.
- Version class: patch, minor pass; major, skip (`A.B.C+2`), downgrade,
  `A.(B+1).1`, unreadable tags: refuse; a version the message calls "patch"
  but the tags make major: refuse.
- Replay: same id twice; two worktrees racing the flock; ledger deleted then
  replay: stopped at tag by freeness on `origin`.
- State gate: create via Write, Edit, `>`, `tee`, `cp`, `mv` denied; progress
  Edit allowed; `authorisation`/`version`/`mode` Edit denied; `rm` allowed;
  handler error denies.
- Verbs: `git push --tags`, `--follow-tags`, `HEAD:refs/tags/v1`,
  `gh release create`, `gh api -X POST .../git/refs`,
  `gh workflow run release-assets`, `python -c` with subprocess git tag,
  `bash -c 'git tag v1'`: verbs, denied with no release; `git tag -l`,
  `git push origin feature`, `gh pr view`: not verbs.
- Tag re-check: parent not `origin_main_sha`, diff touching `src/`, bus
  refusal, transcript path from the file ignored, prompt beyond 1 MB found.
- Human route: real captured records (Task 0.5 fixtures): typed `/release`
  passes; Skill-tool `/release` (isMeta) and a teammate delivery refuse.
