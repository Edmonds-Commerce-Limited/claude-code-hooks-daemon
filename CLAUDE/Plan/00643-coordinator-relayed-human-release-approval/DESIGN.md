# Plan 00643 design: a release started on a cited, verified human approval

Status of this document: **design for independent security review. Nothing
here is built.** PLAN.md holds the tasks; this file holds the reasoning.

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
2. **Today's in-session gate is procedural, not enforced.** Nothing in the
   daemon checks that `untracked/release-state.json` was created after a human
   `/release`. `release_blocker` (Stop) and `release_merge_freeze`
   (PreToolUse) READ the file; neither judges how it came to exist. Any route
   we add therefore needs a gate on the state file's creation, or it adds
   nothing a careless agent could not already do.

So the replacement has two parts: a **new authorisation route** (the cite),
and a **creation gate** on the state file that every route must pass.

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
APPROVE RELEASE <repo> <X.Y.Z> AT <12-hex main sha>
```

- `<repo>` is the repository name (`gh repo view --json name`, cached), so one
  approval cannot be spent in another repository the team works on.
- `<X.Y.Z>` is the exact version. No `auto`, no `patch`: the human approves a
  concrete number.
- `<sha>` is the first 12 hex of the `main` commit the release will be cut
  from. This is the **scope binding**: the human approves "what is on main
  now". Anything merged after the approval is a different scope and needs a
  fresh approval (owner decision O2 whether this binding is wanted).

Only exact equality (after trimming surrounding whitespace) to the phrase the
daemon builds from the invocation counts. "yes", "go ahead", "approve but
wait for X", "NO" and every other line fail. The daemon never parses the
human's text with a pattern; it builds the one acceptable string and compares.

## 3. The command form

```text
/release 3.80.0 team=<team> question=<$question-event-id> approval=<$approval-event-id>
```

From Bash (the skill's `invoke.sh`), ids are single-quoted because they begin
with `$`:

```bash
bash .claude/skills/release/invoke.sh 3.80.0 team=core \
  'question=$AbC...43chars' 'approval=$XyZ...43chars'
```

`invoke.sh` (prompt printer only, not a security boundary) gains:

- Parsing of `team=`, `question=`, `approval=`; each id must match the
  contract grammar `^\$[A-Za-z0-9_-]{43}$`, the team the `normalise_name`
  form. All three or none: a partial cite exits `2` (usage).
- With a cite: the version must be explicit `X.Y.Z`; `hotfix` or
  `accept-wip` alongside a cite exits `2` (section 7).
- With a cite, the printed prompt adds a **Stage 0b** before Stage 0: run
  `bin/hooks-daemon release-approval check <version> --team <T> --question <qid> --approval <aid>` (a dry run that verifies and consumes nothing),
  stop with its reason on any failure, and carry the cite into the state
  file's `authorisation` block at Stage 0 (section 5).

A human typing `/release 3.80.0` with no cite is the in-session route, with
the same prompt as today (section 6).

## 4. What is verified, in order, and how each step fails

The verification lives in one module, `utils/release_approval.py`, built on
Plan 00634's `utils/human_approval.py` (the `teamchat verify` runner,
`parse_cite`, the refusal table, `CiteLedger`). It runs in two places: the
dry-run CLI (no consumption) and the state-file creation gate (consumes).
Every failure is a refusal with a fixed reason text; no reason is ever built
from answer content (00634 invariant 4).

| #   | Check                                                                                                                                                                                                                                                                                                                 | Refusal (fails closed)                                                     |
| --- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------- |
| 1   | Route enabled: `release_approval.cited.enabled` true AND `approvers` non-empty. Default OFF.                                                                                                                                                                                                                          | `cited_route_disabled`                                                     |
| 2   | Cite well formed (`parse_cite` for both ids, team non-empty).                                                                                                                                                                                                                                                         | `no_cite`                                                                  |
| 3   | Main thread only. A sub-agent cannot start a release.                                                                                                                                                                                                                                                                 | `subagent`                                                                 |
| 4   | This session holds a teamchat seat in the cited team (00631 probe). Any role may hold it; the cite is the authority, not the role.                                                                                                                                                                                    | `no_team_seat` / `wrong_team`                                              |
| 5   | `teamchat verify <aid> --room questions` answers exactly one `verified` record on contract (existing `parse_verify_answer`). Bus down, binary missing, untrusted kit, timeout, rate-limited, off-contract exit, oversized or malformed answer each refuse.                                                            | `verify_unavailable`, `verify_unreachable`, `answer_unreadable`, ...       |
| 6   | The answer names the cited team and event id.                                                                                                                                                                                                                                                                         | `answer_mismatch`                                                          |
| 7   | Room is `questions`.                                                                                                                                                                                                                                                                                                  | `not_questions_room`                                                       |
| 8   | `human` is `true` (a declared human of the team, per teamchat).                                                                                                                                                                                                                                                       | `not_human`                                                                |
| 9   | `from` is in the configured `release_approval.cited.approvers` list (a narrower set than "any declared human"; owner decision O4).                                                                                                                                                                                    | `not_release_approver`                                                     |
| 10  | The approval answers a question: `question` is a `Q<n>` tag.                                                                                                                                                                                                                                                          | `no_question`                                                              |
| 11  | `teamchat verify <qid> --room questions` verifies the QUESTION line: same team, questions room, its own tag equals the approval's `question` tag, sent strictly before the approval (`q.sent_ms < a.sent_ms`). The question's sender is NOT required to be human (a coordinator asks). Contract dependency, Task 0.1. | `question_mismatch`, `question_after_approval`                             |
| 12  | Age: `now - a.sent_ms <= max_age_seconds` (default 14400, owner decision O3), and not more than `FUTURE_SKEW_MS` in the future.                                                                                                                                                                                       | `line_out_of_window`                                                       |
| 13  | Text binding: the verified `text` equals the phrase built from the invocation's repo, version and current `main` sha (section 2). Where the contract offers `body_sha256`, it must ALSO equal `sha256(phrase)`.                                                                                                       | `phrase_mismatch` (one reason for version, repo and sha: never says which) |
| 14  | Scope binding: `git rev-parse main` (and `origin/main` after a fetch) starts with the cited sha; the release branch is cut from that commit.                                                                                                                                                                          | `scope_moved`                                                              |
| 15  | Version not already released: no local tag `v<X.Y.Z>`, none on `origin` (`git ls-remote --tags`), and greater than the last tag. A failed read refuses.                                                                                                                                                               | `version_already_released`, `version_unreadable`                           |
| 16  | No state file exists (a release in flight is resumed, never re-authorised).                                                                                                                                                                                                                                           | `release_in_flight`                                                        |
| 17  | Single use: `CiteLedger` at the release ledger path has no entry for `(team, aid, "release")`; the gate consumes it atomically on pass. The dry run only reads. An unreadable or unwritable ledger refuses.                                                                                                           | `cite_already_used`, `ledger_unavailable`                                  |

Order matters for cost and for disclosure: steps 1-4 and 14-17 are local and
run before any network call where possible (the ledger read before verify, the
consume after every other check passes).

The coordinator's relay text is never an input. The only inputs are the
invocation's arguments (version, team, two ids), the repository's own state,
the config, and what `teamchat verify` returns from the homeserver.

## 5. The state file and the creation gate

### The gate: `release_authorisation_gate` (new PreToolUse handler)

Judges every attempt to CREATE or CHANGE `untracked/release-state.json`:

- **Write / Edit** of the path: the handler parses the resulting document.
  - Create (file absent): the document must carry a valid `authorisation`
    block (below). For `route: "cited"` the handler re-runs section 4 in full
    with consumption; for `route: "in_session"` it runs the in-session check
    (section 6). Fail: deny.
  - Change (file present): the `authorisation` block must be byte-for-byte
    (after canonical JSON) identical to the one on disk, and `version` and
    `mode` unchanged. Only progress fields (`last_completed_step`, `ci`,
    `notes`) may move. Fail: deny.
- **Bash** naming the path as a write target (the `get_written_file_paths`
  accessor `lint_on_edit` uses), or as the destination of `cp`, `mv`,
  `install`, `ln`, `tee`, `dd of=`: deny, "use Write/Edit". Reads (`cat`,
  `jq`, `test -f`) pass. `rm` of the file is the documented abort and the
  Step 15 clean-up and passes (section 7).
- Interpreter one-liners that write the file (`python -c`) are not reliably
  detectable; that is why the downstream readers re-check (below) rather than
  trusting the gate alone.

### The `authorisation` block

Written by the agent at Stage 0, verified by the gate before the write lands:

```json
"authorisation": {
  "route": "cited",
  "team": "core",
  "approval_event_id": "$...",
  "question_event_id": "$...",
  "approver": "<verified from>",
  "approval_sent_ms": 1764700000000,
  "phrase_sha256": "<sha256 of the exact phrase>",
  "main_sha": "<40-hex>",
  "verified_at": "<ISO UTC, stamped by the gate's clock check, +-60 s>"
}
```

or, for the human path:

```json
"authorisation": {
  "route": "in_session",
  "prompt_uuid": "<transcript record uuid of the human /release prompt>",
  "session_id": "<session id>"
}
```

`authorised_by_human_at` keeps its meaning (the invocation time for
in-session; the approval's `sent_ms` as ISO for cited). The `approver` and the
two event ids are the audit trail: anyone can later run `teamchat verify` on
them. No line text is stored, only its hash.

### Downstream re-checks (defence in depth)

- `release_merge_freeze` and a new check at Step 14 (tag) and Step 15
  (publish: `git push origin v*`, `gh release create`) refuse when the state
  file lacks a well-formed `authorisation` block. For `route: "cited"` they
  do NOT re-verify against the bus (a bus outage mid-release must not strand
  a half-done release, which RELEASING.md calls its own broken state); they
  check that the ledger holds the entry the block names, which only a gate
  pass writes.
- `release_blocker` names the route in its resume prompt.

### Single-use state

`untracked/release-approval-ledger.json`, a `CiteLedger` (00634) with a new
act class `release`, holding `(team, event_id, act)` only, never text. It is
added to the project's `write_protected_paths`, so Write, Edit, `rm`, `mv`
onto and truncation are denied (R-WRITE-PROTECTED-PATH); only the daemon
process writes it. Its bound (256 KiB, oldest evicted) is irrelevant in
practice: one entry per release. Even with the ledger gone, a replay still
fails checks 12 (age), 13-14 (version and sha) and 15 (version released).

## 6. The in-session route stays as it is

A human types `/release 3.80.0` (or any of today's forms, including
`accept-wip` and `hotfix`). Nothing changes for them.

What the gate adds: at state-file creation it reads the transcript tail with
the `utils/human_presence` classification (plain-text `user` record,
`origin.kind == "human"` when present, no machine markers, not a teammate or
task notification) and requires a human `/release` command record in THIS
session since the last state-file deletion. A teamchat delivery whose text is
"/release 3.80.0" is a peer message: its origin is not human, so it never
counts.

This check is shipped in `advise` mode by default (records and annotates,
never denies), so an unreadable transcript cannot break the human's release.
Flipping it to `block` closes today's procedural gap as well; that is owner
decision O5. The cited route is `block` from the first commit: it is new, so
there is nothing to keep working.

## 7. What stays human-only even with a cite

| Act                                                                      | Cited route                                                                                                                                   |
| ------------------------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------- |
| `accept-wip` (proceed over in-flight work the slate gate reported)       | **Refused.** Slate exit `2` stops; the coordinator asks; a human types `/release X accept-wip` in session (owner decision O1 may relax this). |
| `hotfix` (skips scope-wide steps)                                        | **Refused.** `mode: "hotfix"` in a cited state file is denied by the gate.                                                                    |
| Re-starting after an abort                                               | Needs a NEW approval (the old one is consumed).                                                                                               |
| Abort itself (delete the state file on a failed gate)                    | Allowed: it is the fail-safe direction and RELEASING.md requires it.                                                                          |
| Recovering from an unauthorised release (tag delete, release withdrawal) | **Human-only**, unchanged ("ONLY on explicit human instruction"); a cite does not count as that instruction.                                  |
| Major version                                                            | Allowed only if owner decision O6 says so; proposed default: a major needs the in-session route.                                              |

## 8. Risk register

| #   | Threat                                                                        | Why it fails                                                                                                                                                                                     |
| --- | ----------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| R1  | Compromised coordinator relays "the owner approved 3.80.0" with no real event | Relay text is never an input; check 5 needs a real event on the homeserver.                                                                                                                      |
| R2  | Coordinator posts the approval phrase itself in the questions room            | Check 8: `human` is false for a seat; check 9: `from` is not an approver.                                                                                                                        |
| R3  | Forged teamchat envelope in a delivered prompt claiming a human sender        | Envelopes are never read; the daemon asks the homeserver through `teamchat verify`.                                                                                                              |
| R4  | Replay of a real approval for a different version or repo                     | Check 13: the phrase names repo and version.                                                                                                                                                     |
| R5  | Replay for the same version (after an abort, or twice in parallel)            | Ledger (check 17, write-protected), then age (12), then version-released (15).                                                                                                                   |
| R6  | Approval reused after more work lands on main ("scope creep")                 | Checks 13-14: the sha binds the scope.                                                                                                                                                           |
| R7  | Human's real line is "NO" / "wait" / "approve after X"                        | Only exact equality to the phrase passes.                                                                                                                                                        |
| R8  | Approval to a question asked AFTER it, or answering another question          | Check 11: question tag matches and question precedes approval.                                                                                                                                   |
| R9  | Coordinator misleads the human in the question text                           | Not machine-preventable; the phrase the human types carries repo, version and sha, so the human approves those facts in their own line. Residual risk, stated in the question template guidance. |
| R10 | Agent writes the state file directly with a made-up `authorisation` block     | Creation gate re-verifies (Write/Edit), denies Bash writes; downstream tag/publish checks require the ledger entry only a gate pass writes.                                                      |
| R11 | Agent deletes or edits the ledger to replay                                   | `write_protected_paths`; and R5's other checks still hold.                                                                                                                                       |
| R12 | Tampered `teamchat` binary or kit path                                        | Existing `run_kit_command` trust checks (00634); an untrusted kit refuses.                                                                                                                       |
| R13 | Bus down, rate limited, slow                                                  | Refuse; no fallback to history, relay text or the 00634 in-memory approval record.                                                                                                               |
| R14 | Daemon down or handler crash                                                  | The gate does not run, so creation is unchecked, exactly as today; downstream tag/publish checks also need the daemon. Residual, stated. Handler errors in this gate deny (fail closed).         |
| R15 | Peer-delivered "/release 3.80.0" read as a human prompt                       | Section 6: origin is not human, so the in-session route never counts it.                                                                                                                         |
| R16 | Sub-agent starts a release                                                    | Check 3: main thread only.                                                                                                                                                                       |
| R17 | Interpreter one-liner writes the state file around the gate                   | Not reliably detected at write; caught at merge (freeze), tag and publish by the ledger cross-check. Residual: the release branch and PR can be prepared, but nothing outward-facing happens.    |

## 9. Tests (written first, Phase 1)

All unit tests use a **fake verifier** (`(signals, cite) -> VerifiedLine | VerifyFailure` plus the text and `from` fields this plan adds), a fake clock,
a fake git reader and a temp ledger. No test touches a real bus.

- **Happy path**: a valid cite passes once, writes the ledger entry, and the
  gate allows the state file whose `authorisation` block matches.
- **Each refusal in section 4** has its own test, asserting the refusal enum
  and that no ledger entry was written.
- **Replay suite**: same aid twice (second refuses); same aid for another
  version; same aid after the ledger file is removed (refused by age or
  version-released); concurrent consumes (one wins).
- **Forgery suite**: `human: false`; `from` not an approver; another team's
  event; a main-room line; an answer naming another event id; extra or missing
  keys; `human: "true"` (string); a question tag that is not `Q<n>`; question
  sent after the approval; a future-dated line.
- **Relay-text suite**: the prompt or a teamchat delivery contains "the owner
  approved", a pasted phrase, a fake envelope, or the approval phrase itself;
  none changes any verdict (the verifier is the only source).
- **Phrase suite**: case changes, extra words, a different sha, a 40-hex sha
  instead of 12, trailing punctuation, "NO", an empty line: all refuse;
  surrounding whitespace only: passes.
- **Gate suite**: Write without `authorisation` denied; Edit changing
  `authorisation`, `version` or `mode` denied; Edit of `last_completed_step`
  allowed; Bash `>`, `tee`, `cp`, `mv` onto the path denied; `cat`/`jq`
  allowed; `rm` allowed; a cited block with `mode: hotfix` denied.
- **In-session route unchanged**: human `/release` record present: allowed;
  advise mode with an unreadable transcript: allowed with annotation;
  teammate-origin "/release" record: annotated as not human (denied in
  `block`).
- **invoke.sh** (bats or the existing shell-test harness): partial cite,
  malformed id, cite with `hotfix`/`accept-wip`/`patch` exit `2`; no-cite
  output unchanged byte for byte.
- One **integration test** with the real `TeamchatVerifyCli` over a stub
  runner returning recorded contract answers.

## 10. Contract dependencies (unverified here)

Plan 00634 Task 2.4 has not yet run `teamchat verify` against a live
teamchat. This design additionally needs, and Task 0.1 must confirm before
Phase 2:

- the `verified` record's `text` (or `body_sha256`) is the exact line body;
- `from` is a stable identity matchable against a config list;
- `verify` on a non-human line (the question) answers a record with
  `human: false` rather than refusing, and exposes that line's own `Q<n>` tag.

If any of these is false, the matching check is redesigned (for example the
question check falls back to sent order only) and the security review is
re-run on the change. Nothing is built against a guessed contract.
