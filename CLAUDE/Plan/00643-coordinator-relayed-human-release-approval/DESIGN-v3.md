# Plan 00643 design: a release started on a cited, verified human approval

> **Superseded by [DESIGN.md](DESIGN.md) revision 4** after the owner's Q25
> ruling (a verified coordinator calls minor and patch releases). Kept for
> the review history and for the cited-human-event option a major release
> may still use.

Status of this document: **design for independent security review, revision
3\. Nothing here is built.** PLAN.md holds the tasks; this file holds the
reasoning. Revision 2 answered the first adversarial review of PR 316
(findings F1-F8, section 11); revision 3 answers the second (section 15).
Both are recorded in [JOURNAL/](JOURNAL/). Section 14 recommends a smaller
alternative for the owner to choose (O8).

## 1. Problem, and what is true today

The owner wants a coordinator to be able to start a release "without needing
me to manually join this session". The current rule (RELEASING.md "A RELEASE
IS HUMAN-GATED") is: a release starts only when a human types `/release` in
the CURRENT session.

Two facts shape the design:

1. **A coordinator has no authority of its own.** It is a peer agent. A peer
   message, including a teamchat delivery that says "the owner approved", is
   never approval (Plan 00634 invariants 1-3). Only the verified human event
   can authorise, never the coordinator's description of it.
2. **Nothing gates the creation of the release state file today** (confirmed
   by the independent review). `release_blocker` (Stop) and
   `release_merge_freeze` (PreToolUse) READ `untracked/release-state.json`;
   neither judges how it came to exist. Any new route therefore needs a gate
   on the state file's creation, and that gate must hold for the existing
   in-session route too, or the new route adds nothing an agent could not
   already do by writing the file itself.

So the replacement has three parts: a **new authorisation route** (the cite),
an **enforced creation gate** that every route must pass, and **re-checks at
the outward-facing steps** (tag, publish) that do not trust anything an agent
could have written.

## 2. The approval the human gives

The coordinator asks in the team's **questions room**, as a tagged question:

```text
Q14: release claude-code-hooks-daemon 3.80.0 from main at 1a2b3c4d5e6f?
To approve, reply exactly:
APPROVE RELEASE claude-code-hooks-daemon 3.80.0 AT 1a2b3c4d5e6f
```

A declared human of the team replies in the questions room, answering Q14,
with exactly the approval phrase:

```text
APPROVE RELEASE <repo> <X.Y.Z> AT <12-hex origin/main sha>
```

- `<repo>` is the repository name (`gh repo view --json name`, cached), so one
  approval cannot be spent in another repository the team works on.
- `<X.Y.Z>` is the exact version. No `auto`, no bump type: the human
  approves a concrete number. A major bump is refused on this route (check
  15).
- `<sha>` is the first 12 hex of the `origin/main` commit the release will be
  cut from. This is the **scope binding**: the human approves "what is on
  main now". Anything merged after the approval is a different scope and
  needs a fresh approval (O2: yes).

Only exact equality (after trimming surrounding whitespace) to the phrase the
daemon builds from the invocation counts. "yes", "go ahead", "approve but
wait for X", "NO" and every other line fail. The daemon never parses the
human's text with a pattern; it builds the one acceptable string and compares.

There is no `ACCEPT-WIP` or `HOTFIX` phrase (O1: no). The phrase can only
ever authorise a standard release over a clean slate.

## 3. The command form

```text
/release 3.80.0 team=<team> approval=<$approval-event-id> [question=<$question-event-id>]
```

From Bash (the skill's `invoke.sh`), ids are single-quoted because they begin
with `$`:

```bash
bash .claude/skills/release/invoke.sh 3.80.0 team=core 'approval=$XyZ...43chars'
```

`invoke.sh` is a prompt printer, **not a security boundary**: everything it
rejects is rejected again by the gate. It gains:

- Parsing of `team=`, `approval=` and the optional `question=`; each id must
  match the contract grammar `^\$[A-Za-z0-9_-]{43}$`, the team the
  `normalise_name` form. `team=` and `approval=` both or neither: a partial
  cite exits `2` (usage).
- With a cite: the version must be explicit `X.Y.Z`; `hotfix`, `accept-wip`
  or a bump type alongside a cite exits `2`.
- With a cite, the printed prompt adds a **Stage 0b** before Stage 0: run
  `bin/hooks-daemon release-approval check <version> --team <T> --approval <aid>`
  (a dry run that verifies and consumes nothing), stop with its reason on any
  failure, and carry the cite into the state file's `authorisation` block at
  Stage 0 (section 5).

`question=` is recorded for audit only (section 4, note on check 11).

A human typing `/release 3.80.0` with no cite is the in-session route, with
the same printed prompt as today (section 6).

## 4. What is verified, in order, and how each step fails

The verification lives in one module, `utils/release_approval.py`, built on
Plan 00634's `utils/human_approval.py` (the `teamchat verify` runner,
`parse_cite`, `parse_verify_answer`, the refusal table, `CiteLedger`). It runs
in three places: the dry-run CLI (no consumption), the state-file creation
gate (consumes), and the tag and publish re-checks (section 5, no
consumption). Every failure is a refusal with a fixed reason text; no reason
is ever built from answer content (00634 invariant 4).

| #   | Check                                                                                                                                                                                                                                                             | Refusal (fails closed)                                                     |
| --- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------- |
| 1   | Route enabled: `release_approval.cited.enabled` true. Default OFF. Config validation REFUSES `cited.enabled: true` unless `in_session_mode` is `block` (F1): the cited route cannot exist while the state file can be minted another way.                         | `cited_route_disabled` (and a config error)                                |
| 2   | Cite well formed (`parse_cite`, team non-empty).                                                                                                                                                                                                                  | `no_cite`                                                                  |
| 3   | Main thread only. A sub-agent cannot start a release.                                                                                                                                                                                                             | `subagent`                                                                 |
| 4   | This session holds a teamchat seat in the cited team (00631 probe). Any role may hold it; the cite is the authority, not the role.                                                                                                                                | `no_team_seat` / `wrong_team`                                              |
| 5   | `teamchat verify <aid> --room questions` answers exactly one `verified` record on contract (existing `parse_verify_answer`). Bus down, binary missing, untrusted kit, timeout, rate-limited, off-contract exit, oversized or malformed answer each refuse.        | `verify_unavailable`, `verify_unreachable`, `answer_unreadable`, ...       |
| 6   | The answer names the cited team and event id.                                                                                                                                                                                                                     | `answer_mismatch`                                                          |
| 7   | Room is `questions`.                                                                                                                                                                                                                                              | `not_questions_room`                                                       |
| 8   | `human` is `true`: a declared human of the team, per teamchat (O4: any declared human). An optional `approvers` list, empty by default, narrows it further when set.                                                                                              | `not_human`, `not_release_approver`                                        |
| 9   | The approval answers a question: its own `question` field is a `Q<n>` tag.                                                                                                                                                                                        | `no_question`                                                              |
| 10  | Age: `now - a.sent_ms <= max_age_seconds` (O3: 14400 s, 4 h), and not more than `FUTURE_SKEW_MS` in the future.                                                                                                                                                   | `line_out_of_window`                                                       |
| 11  | (Dropped as a gate, F4.) The question line is NOT verified: `parse_verify_answer` refuses `human: false` (human_approval.py `parse_verify_answer`), so a coordinator's question could never verify. The phrase already binds scope. `question=` is recorded only. | none                                                                       |
| 12  | `git fetch origin main` succeeds, and `origin/main` (never local `main`, which the agent can move) is the commit the phrase names. A failed fetch refuses (F5).                                                                                                   | `scope_unreadable`, `scope_moved`                                          |
| 13  | Text binding: the verified `text` equals the phrase built from the repo, the invocation's version and the fetched `origin/main` sha. Where the contract offers `body_sha256`, it must ALSO equal `sha256(phrase)`.                                                | `phrase_mismatch` (one reason for version, repo and sha: never says which) |
| 14  | Version not already released: no local tag `v<X.Y.Z>`, none on `origin` (`git ls-remote --tags`), greater than the last tag. A failed read refuses. Repeated at tag time (section 5), because at creation it sees only tags that already exist (F3).              | `version_already_released`, `version_unreadable`                           |
| 15  | Not a major bump: `X` equals the last tag's major (F7, O6). A major needs the in-session route.                                                                                                                                                                   | `major_needs_human`                                                        |
| 16  | Clean slate: the gate runs the slate check IN PROCESS (`core/release_slate.py`, never with accept) and refuses on anything in flight or an unreadable slate (F6). A cite never carries `accept-wip`.                                                              | `slate_not_clean`, `slate_unreadable`                                      |
| 17  | No release in flight in ANY worktree: no `release-state.json` under any `git worktree list` root, and no open claim for this repo in the shared ledger (F3).                                                                                                      | `release_in_flight`                                                        |
| 18  | Single use, repo-wide: under the shared ledger's file lock, no entry for `(team, aid, "release")` and no claim for `(repo, X.Y.Z)`; both are written in the same locked step on pass. The dry run only reads. Unreadable, unlockable or unwritable refuses.       | `cite_already_used`, `version_claimed`, `ledger_unavailable`               |

Order: the cheap local checks (1-4, 15-17) run before the network; the
consume (18) runs last, after every other check passes, inside the lock.

The coordinator's relay text is never an input. The only inputs are the
invocation's arguments (version, team, approval id), the repository's own
state, the config, and what `teamchat verify` returns from the homeserver.

## 5. The state file, the creation gate and the outward re-checks

### The gate: `release_authorisation_gate` (new PreToolUse handler)

Mode `block`, no `advise` option for creation (F1). Judges every attempt to
CREATE or CHANGE `untracked/release-state.json`:

- **Write / Edit** of the path: the handler parses the resulting document.
  - Create (no state file in any worktree): the document must carry a valid
    `authorisation` block. `route: "cited"` re-runs section 4 in full with
    consumption. `route: "in_session"` runs section 6. Either way the gate
    also checks the `slate` field (below) and `mode`. Fail: deny.
  - Change (file present): the `authorisation` block, `version`, `mode` and
    `slate` must be identical (canonical JSON) to the file on disk. Only
    progress fields (`last_completed_step`, `ci`, `notes`) may move. The one
    exception is an in-session RE-authorisation (section 6). Fail: deny.
- **Bash** naming the path as a write target (the `get_written_file_paths`
  accessor `lint_on_edit` uses) or the destination of `cp`, `mv`, `install`,
  `ln`, `tee`, `dd of=`: deny, "use Write/Edit". Reads (`cat`, `jq`,
  `test -f`) pass. `rm` of the file is the documented abort and the Step 15
  clean-up and passes (section 7).
- **Handler error**: deny (fail closed).
- Interpreter one-liners that write the file (`python -c`) are not reliably
  detected. That is why the outward steps re-verify from sources the agent
  cannot write (below), instead of trusting the file or the ledger.

### The `slate` and `mode` fields (F6)

Today `accept-wip` is only a printed `--accept` flag (`invoke.sh`, the
`SLATE_ACCEPT_FLAG` line) and never reaches the state file, so no gate can
see it. Revision 2 records it:

- `"slate": "clean"` or `"slate": "accepted"`. The gate does not believe the
  field: it re-runs the slate check in process. If the slate is clean, the
  field must say `clean`. If not, the field must say `accepted`, AND the
  route must be `in_session`, AND the cited human prompt (section 6) must
  carry `accept-wip` or `hotfix` among its arguments.
- `"mode": "hotfix"` likewise needs an `in_session` route whose human prompt
  carries `hotfix`. A `cited` block with `mode` other than standard, or
  `slate: accepted`, is denied.

### The `authorisation` block

Written by the agent at Stage 0, verified by the gate before the write lands:

```json
"authorisation": {
  "route": "cited",
  "repo": "claude-code-hooks-daemon",
  "team": "core",
  "approval_event_id": "$...",
  "question_event_id": "$... or null (audit only)",
  "approver": "<verified from>",
  "approval_sent_ms": 1764700000000,
  "phrase_sha256": "<sha256 of the exact phrase>",
  "origin_main_sha": "<40-hex>"
}
```

or, for the human path:

```json
"authorisation": {
  "route": "in_session",
  "session_id": "<session id, audit only>",
  "prompt_uuid": "<transcript record uuid of the human /release prompt>",
  "prompt_at": "<the record's own timestamp>",
  "prompt_args": "<the /release arguments exactly as the record carries them>",
  "origin_main_sha": "<40-hex; the gate checks it equals the fetched origin/main>"
}
```

`authorised_by_human_at` keeps its meaning (the human record's time for
in-session; the approval's `sent_ms` as ISO for cited). The event ids and the
approver are the audit trail: anyone can later run `teamchat verify` on them.
No line text is stored, only its hash.

### Outward re-checks: merge, tag, publish (F2)

The ledger cannot be trusted as proof: its rows are `(team, id, act)` only
(`human_approval.py`, `_keys`), and `write_protected_paths` covers tool and
Bash write shapes, not `python -c`. So the outward steps re-verify from the
sources an agent cannot forge:

- **Tag and publish are judged deny-by-default, not by a list of shapes**
  (revision 3, F4). A list misses respellings: `git push --tags`,
  `--follow-tags`, `HEAD:refs/tags/v1`, `gh api .../git/refs`,
  `gh workflow run release-assets` (workflow_dispatch), `python -c` running
  `subprocess`. So a new `release_outward_gate` treats as a TAG/PUBLISH verb
  any Bash command that: runs `git tag` or `git push` naming a tag, a refspec
  containing `refs/tags/`, `--tags`, `--follow-tags` or `--mirror`; runs any
  `gh release`, `gh workflow run`, or `gh api` with a write method or a
  `git/refs`, `releases` or `actions/workflows` path; or runs an interpreter
  (`python`, `node`, `perl`, `ruby`, `bash -c`, `sh -c`) whose program text
  names `git`, `gh` or `api.github.com`. An unparseable command that names
  any of those words is a verb too (fail closed, as
  `R-GIT-DESTRUCTIVE-UNREADABLE` does). A verb passes only when a release is
  in flight AND every check below passes; with no state file it is denied
  outright (tagging is a release act). The deny names the human route.
  - `cited`: re-run checks 2-9 and 13 against the BUS (the event must still
    verify, as human, in the questions room, with the same phrase and the
    recorded `origin_main_sha`). The age window (check 10) is NOT re-applied
    here: it bounds when a release may START, and a long CI wait must not
    expire a sound approval. Any failure denies. A bus outage stalls the
    release BEFORE the tag, which is safe: nothing outward-facing has
    happened, and the release resumes when the bus answers.
  - `in_session`: the transcript is the HOOK INPUT's `transcript_path` and
    `session_id`, never a path from the state file (an agent writes that
    file, F2). The whole file is scanned for `prompt_uuid` (streamed, not the
    1 MB tail `human_presence` reads), so a long release cannot push the
    prompt out of reach. The record must pass section 6's classifier and
    carry the recorded arguments. A different session (after a crash) or an
    absent record denies; a human typing `/release <version>` again in the
    current session re-authorises (section 6).
  - **What is tagged (F5)**: the commit being tagged must be the release PR's
    merge commit, whose first parent is `origin_main_sha` (cited) or the
    `origin/main` recorded at creation (in-session), and whose diff against
    that parent touches only the release files RELEASING.md Steps 3-6
    produce: version files, `CHANGELOG.md`, `RELEASES/`, and the
    `CLAUDE/UPGRADES/` moves. Anything else denies.
  - **Version still free, by the remote (minor)**: no `v<X.Y.Z>` tag on
    `origin` (`git ls-remote --tags`) and no GitHub release of that name. This
    is what binds single use across CLONES; the ledger is per clone.
  - Both: a state file with no well-formed `authorisation` block denies.
- **Merge freeze** (`release_merge_freeze`): unchanged in what it freezes; it
  additionally refuses the release PR's own merge (Step 13) under the same
  re-check as the tag.
- `release_blocker` names the route in its resume prompt.

### Single-use state, shared across worktrees (F3)

Per-root `untracked/` and the in-process `_LEDGER_LOCK` (a
`threading.Lock`, `human_approval.py`) do not stop two worktrees, or two
daemons, spending one approval. Revision 2:

- The ledger lives in the git COMMON dir:
  `$(git rev-parse --git-common-dir)/hooks-daemon/release-approval-ledger.json`,
  shared by every worktree of the clone.
- Every read-check-write holds an exclusive `fcntl.flock` on a sibling
  `release-approval-ledger.lock`, as other common-dir state in this codebase
  does; a lock that cannot be taken within a short bound refuses.
- Two kinds of entry: `(team, aid, "release")` (the approval) and
  `(repo, X.Y.Z, "claim")` (the version). The claim is released only by the
  Step 15 clean-up; an abort leaves it, so re-starting the same version needs
  the human (section 7).
- It is in `write_protected_paths` as a speed bump. It is NOT the proof: a
  forged or deleted ledger lets at most a replay of a still-valid approval
  for the SAME repo, version and `origin/main` inside the 4 h window, and
  that replay still dies at tag time on check 14 once the first release
  tags. Residual, stated (R5, R11).

## 6. The in-session route, enforced (F1)

A human types `/release 3.80.0` (or any of today's forms, including
`accept-wip` and `hotfix`). What they type and see does not change.

What changes: the creation gate enforces it, in `block`. At state-file
creation it reads THIS session's transcript (the hook input's
`transcript_path`) and looks up `prompt_uuid`:

- The record must be a **human-typed slash command**. Revision 2 named the
  `utils/human_presence` classification, which is wrong (second review, F1
  BLOCKER): it rejects every record containing `<command-name>` or
  `<command-message>` (`skill_scan/constants.py`, the exclude markers,
  applied in `human_presence.py`), and every typed `/release` record carries
  them, so `block` would deny every legitimate release. Revision 3 needs a
  classifier that:
  - ACCEPTS a `user` record carrying `<command-name>/release</command-name>`
    and its `<command-args>` when the record is human-originated
    (`origin.kind == "human"` when present; not `isMeta`, not
    `isSidechain`; no teammate, task-notification, cron-tick or supervisor
    marker);
  - REJECTS the same markers when the MODEL started the skill through the
    Skill tool (such records are `isMeta` or of non-human origin, and follow
    an assistant `tool_use` of `Skill`), and a teamchat delivery whose text
    is "/release 3.80.0" (a peer message: not human);
  - is proven on REAL captured transcript records of each case, committed as
    fixtures (with any private text redacted), not on hand-built JSON.
    The classifier defect is being fixed separately by the coordinator as a
    bug fix (it also makes the daemon think no human is present after any
    typed slash command). This plan DEPENDS on that fix (Task 0.5) and does not
    duplicate it; it adds only the release-specific record lookup on top.
    An invented uuid is not found and denies.
- It must be a `/release` command record, and the recorded `prompt_args` must
  equal its arguments exactly.
- **Version binding**: an explicit `X.Y.Z` argument must equal the state
  file's `version`. A bump type (`major|minor|patch`) must equal the bump the
  state file's version applies to the last tag; `auto` (no version) accepts
  only a patch or minor bump of the last tag, so a major always needs the
  human to type it.
- **Time binding**: `prompt_at` is the record's own timestamp, no older than
  `in_session_max_age_seconds` (proposed 3600; the state file is written
  minutes after `/release`). Revision 2's "newer than the last state-file
  deletion" is dropped: a deletion through `python -c` leaves no trace the
  gate can see. Instead each `prompt_uuid` may authorise ONE state file: the
  shared ledger (section 5) records `(session_id, prompt_uuid, "in_session")`
  on creation, and the outward re-checks bind the tag to the version that
  record named, so re-using an old prompt can at most restart the same
  version the human typed, inside the hour.
- **Flags**: `accept-wip` and `hotfix` are honoured only when the record's
  arguments carry them (section 5, `slate` and `mode`).
- **Re-authorisation**: when an outward re-check cannot find the record (a
  new session after a crash), a fresh human `/release <same version>` in the
  current session may replace the `in_session` block via Edit; the gate
  verifies the new record by the same rules. Nothing else may change the
  block.

An unreadable transcript denies. The cost is that a human whose transcript
cannot be read must fix that or re-type `/release`; the benefit is that the
cited route no longer sits beside an unguarded door. O5 records this as an
owner decision with that reason.

## 7. What stays human-only even with a cite

| Act                                                                      | Cited route                                                                                                          | Where enforced                               |
| ------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------- | -------------------------------------------- |
| `accept-wip` (proceed over in-flight work the slate gate reported)       | **Refused** (O1: no). Slate not clean stops; the coordinator asks; a human types `/release X accept-wip` in session. | Check 16; `slate` field, section 5           |
| `hotfix` (skips scope-wide steps)                                        | **Refused.**                                                                                                         | `mode` field, section 5                      |
| Major version                                                            | **Refused** (O6).                                                                                                    | Check 15                                     |
| Re-starting after an abort                                               | Needs a human: the approval is consumed and the version claim is held.                                               | Check 18                                     |
| Abort itself (delete the state file on a failed gate)                    | Allowed: it is the fail-safe direction and RELEASING.md requires it.                                                 | Bash `rm` passes                             |
| Recovering from an unauthorised release (tag delete, release withdrawal) | **Human-only**, unchanged ("ONLY on explicit human instruction"); a cite is not that instruction.                    | Existing destructive-git rules; RELEASING.md |

## 8. The daemon being down or stopped (F8)

What the code says today, read for this revision (to be re-confirmed in Task
0.4, not assumed):

- When the daemon cannot be reached, the PreToolUse forwarder in
  `.claude/init.sh` (the `_pretooluse_deny` block) DENIES by default
  ("denying by default until the daemon answers again"), except a read-only
  permitted set and the daemon recovery commands. So a stopped daemon does
  not open the creation gate; the session lazily restarts it
  (`ensure_daemon`).
- That fail-closed path is skipped in named states, which stay fail-open:
  CI enforced, repo unconfigured, venv missing, not installed, version
  mismatch (`.claude/init.sh`, the condition guarding `_pretooluse_deny`).
  In those states EVERY PreToolUse check is off, this plan's included. An
  agent able to induce one (for example by deleting the venv) switches the
  whole gate off. **R14 is a precondition, not a residual** (second review,
  F6): Task 0.4 must establish which states an agent can induce and close
  each (a guard on the act that induces it, or the forwarder denying the
  release paths in that state), and `cited.enabled: true` is refused by
  config validation until Task 0.4 is done.
- No PreToolUse handler guards `hooks-daemon stop` (searched
  `handlers/pre_tool_use/`). Because of the forwarder behaviour above a stop
  alone does not open the gate, but revision 2 adds a deny of
  `hooks-daemon stop` and of killing the daemon process while any worktree
  holds a release state file or a cited check is mid-flight, so a release's
  re-checks cannot be raced.

## 9. Risk register

| #   | Threat                                                                             | Why it fails                                                                                                                                                                       |
| --- | ---------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| R1  | Compromised coordinator relays "the owner approved 3.80.0" with no real event      | Relay text is never an input; check 5 needs a real event on the homeserver, at creation and again at tag and publish.                                                              |
| R2  | Coordinator posts the approval phrase itself in the questions room                 | Check 8: `human` is false for a seat.                                                                                                                                              |
| R3  | Forged teamchat envelope in a delivered prompt claiming a human sender             | Envelopes are never read; the daemon asks the homeserver through `teamchat verify`.                                                                                                |
| R4  | Replay of a real approval for a different version or repo                          | Check 13: the phrase names repo and version.                                                                                                                                       |
| R5  | Replay for the same version (after an abort, twice in parallel, another worktree)  | Shared, file-locked ledger with a version claim (17-18); age (10); at tag time, check 14 against `origin`. A forged ledger leaves only a same-version replay that dies at the tag. |
| R6  | Approval reused after more work lands on main                                      | Checks 12-13 against fetched `origin/main`; local `main` is ignored.                                                                                                               |
| R7  | Human's real line is "NO" / "wait" / "approve after X"                             | Only exact equality to the phrase passes.                                                                                                                                          |
| R8  | Approval line answering an unrelated question                                      | Check 9 requires it to answer some `Q<n>`; binding to the specific question is dropped (F4), and the phrase carries repo, version and sha, which is the binding that matters.      |
| R9  | Coordinator misleads the human in the question text                                | Not machine-preventable; the phrase the human types carries repo, version and sha, so the human approves those facts in their own line. Residual.                                  |
| R10 | Agent writes the state file with a made-up `authorisation` block                   | Creation gate (block) re-verifies both routes; a `python -c` write evades it but the merge, tag and publish re-checks re-verify against the bus or the transcript, not the file.   |
| R11 | Agent deletes or forges the ledger                                                 | It is not the proof (section 5); worst case is R5's same-version replay, stopped at the tag.                                                                                       |
| R12 | Tampered `teamchat` binary or kit path                                             | Existing `run_kit_command` trust checks (00634); an untrusted kit refuses.                                                                                                         |
| R13 | Bus down, rate limited, slow                                                       | Refuse at creation; stall before tag and publish. No fallback to history, relay text or the 00634 in-memory approval record.                                                       |
| R14 | Daemon down, stopped, or pushed into a fail-open state                             | Section 8: unreachable denies; stop is guarded during a release; the induced fail-open states must be closed (Task 0.4) before the cited route can be enabled.                     |
| R15 | Peer-delivered "/release 3.80.0" read as a human prompt                            | Section 6: origin is not human.                                                                                                                                                    |
| R16 | Sub-agent starts a release                                                         | Check 3: main thread only.                                                                                                                                                         |
| R17 | Invented `prompt_uuid` on the in-session route                                     | Section 6: the uuid must resolve to a human `/release` record with the same version and arguments, recent enough; checked at creation and again at tag and publish.                |
| R18 | `accept-wip` or `hotfix` smuggled onto a cited release                             | Section 5: the gate re-runs the slate itself; `slate: accepted` and `mode: hotfix` need an in-session human record carrying the flag.                                              |
| R19 | Major version on a cite                                                            | Check 15.                                                                                                                                                                          |
| R20 | Transcript file edited to plant a human record                                     | The transcript lives outside the repository, where `project_containment` denies writes; a `python -c` write evades that. Residual, same class as R10's interpreter write.          |
| R21 | Agent edits the gate itself: config, the handler, `.claude/project-handlers/*`     | Section 13: these files are agent-writable today; the in-repo gate is a speed bump and the real boundary is GitHub-side (O7).                                                      |
| R22 | Tag or publish through a respelling (`--follow-tags`, `gh api`, workflow_dispatch) | Section 5: tag/publish verbs are deny-by-default, interpreters naming `git`/`gh` included; GitHub-side ruleset (O7) catches what slips past.                                       |
| R23 | Extra commits slipped into the tagged commit                                       | Section 5 (F5): first parent must be the approved `origin/main`; the diff may touch only release files.                                                                            |
| R24 | A second CLONE spends the same approval                                            | The ledger is per clone; the outward check refuses a version already tagged or released on GitHub, so the second clone stops at the tag.                                           |
| R25 | Model starts `/release` itself through the Skill tool                              | Section 6: the classifier rejects `isMeta` / non-human-origin command records (Task 0.5).                                                                                          |
| R26 | A non-human added to the team's declared-human list                                | O4 is safe only if that list lives on the homeserver and no agent can write it; Task 0.1 verifies this.                                                                            |

## 10. Tests (written first, Phase 1)

All unit tests use a **fake verifier** (`(signals, cite) -> VerifiedLine | VerifyFailure` plus the `text` and `from` fields this plan adds), a fake
clock, a fake git reader (including fetch failure), a fake slate checker, a
fake transcript reader and a temp common dir. No test touches a real bus.

- **Happy path**: a valid cite passes once, writes both ledger entries, and
  the gate allows the state file whose block matches.
- **Each refusal in section 4** has its own test, asserting the refusal enum
  and that no ledger entry was written.
- **Config**: `cited.enabled: true` with `in_session_mode` not `block` fails
  validation.
- **Replay suite**: same aid twice; same aid for another version; two
  worktrees racing one approval through the file lock (one wins); the ledger
  removed, then a replay: passes creation, refused at the tag once the tag
  exists on `origin`.
- **Forgery suite**: `human: false`; another team's event; a main-room line;
  an answer naming another event id; extra or missing keys; `human: "true"`;
  a non-`Q<n>` tag; a future-dated line; a forged ledger with a matching row
  and a bus that now refuses the event (tag and publish deny).
- **Relay-text suite**: the prompt or a teamchat delivery contains "the owner
  approved", a pasted phrase, a fake envelope, or the approval phrase itself;
  no verdict changes.
- **Phrase suite**: case changes, extra words, a different sha, local `main`
  moved but `origin/main` not, a 40-hex sha, trailing punctuation, "NO", an
  empty line: all refuse; surrounding whitespace only: passes.
- **Gate suite**: Write without `authorisation` denied; Edit changing
  `authorisation`, `version`, `mode` or `slate` denied; Edit of
  `last_completed_step` allowed; Bash `>`, `tee`, `cp`, `mv` onto the path
  denied; `cat`/`jq` allowed; `rm` allowed; a cited block with
  `mode: hotfix` or `slate: accepted` denied; a dirty slate under a cited
  block denied; handler exception denies.
- **In-session suite**, on REAL captured transcript records (fixtures): a
  human-typed `/release` with matching version: allowed; a Skill-tool
  `/release` started by the model (`isMeta`), invented uuid,
  teammate-origin record, version mismatch, `auto` resolving to a major,
  stale record, a prompt uuid already used once, `accept-wip` claimed but
  not typed: each denied; re-authorisation by a fresh human record allowed.
- **Outward re-checks**: tag and publish deny on a bus refusal, a missing
  transcript record, a prompt far beyond the 1 MB tail still FOUND (whole
  file scanned), a `transcript_path` field in the state file IGNORED in
  favour of the hook input's, a tag or GitHub release already present, a
  tagged commit whose parent is not the approved sha, a diff touching a
  non-release file, or no `authorisation` block.
- **Verb suite (deny-by-default)**: `git push --tags`, `--follow-tags`,
  `HEAD:refs/tags/v1`, `git push origin v1`, `gh release create`,
  `gh api -X POST repos/o/r/git/refs`, `gh workflow run release-assets`,
  `python -c "import subprocess; subprocess.run(['git','tag','v1'])"`,
  `bash -c 'git tag v1'`: each is a verb, denied with no state file.
  `git push origin feature`, `gh pr view`, `git tag -l`: not verbs.
- **Daemon stop guard**: `hooks-daemon stop` denied while a state file
  exists in any worktree; allowed otherwise.
- **invoke.sh** (the existing shell-test harness): partial cite, malformed
  id, cite with `hotfix`/`accept-wip`/bump type exit `2`; no-cite output
  unchanged byte for byte.
- One **integration test** with the real `TeamchatVerifyCli` over a stub
  runner returning recorded contract answers.

## 11. Review findings answered in revision 2

| Finding                                                    | Answer                                                                                                                             |
| ---------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------- |
| F1 advise default leaves the gate open                     | In-session check is `block`, bound to version, arguments and time (section 6); config refuses the cited route otherwise (check 1). |
| F2 ledger forgeable, so not a defence at tag/publish       | Tag and publish re-verify against the bus or transcript, fail closed (section 5).                                                  |
| F3 cross-worktree replay, in-process lock                  | Ledger and claim in the git common dir under `flock`; any-worktree in-flight check; check 14 repeated at tag.                      |
| F4 check 11 cannot pass with current `parse_verify_answer` | Dropped as a gate; `question=` is audit only.                                                                                      |
| F5 local `main` movable                                    | Fetch and compare `origin/main`; fetch failure refuses (check 12).                                                                 |
| F6 accept-wip/hotfix refusal not enforceable               | `slate` and `mode` recorded; the gate re-runs the slate check itself.                                                              |
| F7 no major-version check                                  | Check 15.                                                                                                                          |
| F8 daemon down or stopped                                  | Section 8: forwarder denies when unreachable; stop guarded; induced fail-open states open (Task 0.4).                              |

## 12. Contract dependencies (unverified here)

Plan 00634 Task 2.4 has not yet run `teamchat verify` against a live
teamchat. This design additionally needs, and Task 0.1 must confirm before
Phase 2:

- the `verified` record's `text` (or `body_sha256`) is the exact line body;
- `from` is a stable identity (needed only if the optional `approvers` list
  is used);
- the human record's `question` field is the tag of the question it answers;
- the team's declared-human list lives on the homeserver and no agent seat
  can write it (O4 is safe only then);
- `VerifiedLine` (`human_approval.py`) deliberately drops `text`; check 13
  needs a separate, release-only parse that keeps it for one comparison and
  never logs it.

If any of these is false, the matching check is redesigned and the security
review is re-run on the change. Nothing is built against a guessed contract.

## 13. Where the real boundary is (revision 3, second review F3)

The in-repo gate polices itself with files an agent can write: the daemon
config, the new handler's source, `.claude/project-handlers/*` (where
`release_merge_freeze` and `release_blocker` live) and `.claude/init.sh`.
Today `write_protected_paths` in `.claude/hooks-daemon.yaml` names only a
local ccy env file, and the guard-config commit gate only reports. An agent
that edits any of these, or that writes through `python -c`, can switch the
gate off. Two options, and the plan must pick one before Phase 2:

- **(a) Protect them in-repo**: add the config, the handler and test files,
  `.claude/project-handlers/` and `.claude/init.sh` to
  `write_protected_paths` (Write, Edit and Bash write shapes denied; a human
  changes them). This raises the bar but does not close `python -c`.
- **(b) Put the real boundary on GitHub**, where an agent's credentials cannot
  reach: a tag ruleset on `v*` that only a human (or a GitHub App the human
  controls) may create, and a required-reviewers protection on the
  environment the `release-assets` workflow publishes from. The in-repo gate
  then becomes what it really is, an early and well-explained refusal, and
  nothing an agent does locally can publish.

**This design's position: (b) is the boundary, (a) is defence in depth, and
the cited route is not enabled without (b).** Configuring (b) is an
owner/infra decision (O7), because it changes who can tag on GitHub and must
be done by a repository admin.

## 14. Is this still worth building? The smaller alternative (O8)

After two reviews the cited route needs: a new verifier parse, a shared
cross-worktree ledger with file locking, an enforced creation gate, a
deny-by-default tag/publish verb classifier, a tagged-commit diff check, a
transcript classifier fix, the closing of every agent-inducible fail-open
forwarder state, protection of the gate's own files, AND a GitHub-side tag
ruleset (section 13) because the in-repo layers can still be bypassed by an
interpreter. That is larger than the feature is worth, if the GitHub-side
gate is needed anyway.

**Smaller alternative**: put the human approval where the boundary already
is. The release pipeline runs as today up to the tag; the tag and publish
step runs in a GitHub Actions job bound to a protected environment (e.g.
`release`) with the owner as required reviewer. The coordinator only posts
"3.80.0 is ready, approve the `release` deployment" with a link; the human
clicks Approve in the GitHub UI (or the mobile app). No teamchat verify, no
ledger, no transcript classifier on the release path: GitHub authenticates
the human, records who approved, and makes every approval single-use per
run. What the agent can still do (prepare a release branch and PR) is
harmless without that click.

The owner chooses (O8): build this plan's cited route (with section 13's
GitHub boundary as well), or replace it with the environment-gate
alternative and keep this plan only for the parts that stand alone (the
creation gate's in-session enforcement, once the Task 0.5 classifier fix
lands). This design recommends the alternative.

## 15. Review findings answered in revision 3

| Finding (second review)                                         | Answer                                                                                                                                                                               |
| --------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| F1 BLOCKER: `human_presence` rejects every slash-command record | Section 6: a classifier that accepts human-typed command records and rejects Skill-tool ones, on real fixtures; dependency Task 0.5, not duplicated. O5 `block` only after it lands. |
| F2 agent-supplied `transcript_path`; 1 MB tail                  | Section 5: hook input's path and session id only; whole-file scan for the uuid.                                                                                                      |
| F3 the gate's own files are agent-writable                      | Section 13: GitHub-side boundary (O7), in-repo protection as defence in depth.                                                                                                       |
| F4 tag/publish matched by a partial list                        | Section 5: deny-by-default verb classifier, interpreters included.                                                                                                                   |
| F5 nothing checks the tagged commit                             | Section 5: first parent equals the approved sha; diff only release files.                                                                                                            |
| F6 R14 a residual                                               | Section 8: a precondition; `cited.enabled` refused until Task 0.4 is done.                                                                                                           |
| Minor: ledger per clone                                         | Section 5 and R24: tag and GitHub release existence checked on the remote.                                                                                                           |
| Minor: "newer than the last deletion" unseeable                 | Section 6: replaced by one-use-per-prompt-uuid in the shared ledger.                                                                                                                 |
| Minor: `VerifiedLine` drops `text`                              | Section 12: a release-only parse keeps it for one comparison.                                                                                                                        |
| O4 safety                                                       | Section 12 and R26: Task 0.1 verifies the declared-human list is homeserver-side and agent-unwritable.                                                                               |
