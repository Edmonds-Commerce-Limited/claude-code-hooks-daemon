# Plan 00479: subscription usage monitor and ceiling

**Status**: In Progress
**Created**: 2026-10-02
**Owner**: dev
**Priority**: Medium
**Recommended Executor**: Sonnet
**Execution Strategy**: Sub-Agent Orchestration
**GitHub Issue**: #104 (the single-thread cutoff, Phase 7); #132 (re-evaluating a pause early, Phase 8)

## Overview

The owner asked for two things.

1. **Show subscription usage in the status line**: the 5-hour and weekly windows, as other
   status lines already do.
2. **Add a host-level usage ceiling.** An unattended long-running session, such as the
   cron-driven SDLC loop, stops taking on work once usage passes a configured threshold (say
   80% used). The rest of the subscription is then left for other people and sessions.

The data is already arriving. Every Status payload this daemon receives carries
`rate_limits.five_hour` and `rate_limits.seven_day`, each with `used_percentage` (0 to 100)
and `resets_at` (epoch seconds), and nothing reads them. No other hook event carries usage,
so the daemon keeps the latest snapshot from the Status event and its other handlers read
it. [RESEARCH.md](RESEARCH.md) holds the payload schema, how community status lines render
it, and how a hook can halt a session.

The ceiling is configured per host, building on the session hostname from Plan 00470
Task 6.1. The effective hostname is `HOOKS_DAEMON_HOSTNAME`, then `CCY_HOST_HOSTNAME`, then
the system hostname, read from the session's own environment. Owner ruling: hosts are the
TOP-LEVEL key, each with its own settings. A key is a label; an optional `pattern` sub-key
holds an `fnmatch` glob (case-sensitive, as `cron_hosts.hostname_matches` already uses). With
no `pattern`, the label itself is the exact hostname.

```yaml
hosts:
  sdlc-runner:                  # a label
    pattern: "cchd-sdlc-*"      # glob against the effective hostname; omitted = the label
    usage_ceiling:
      max_used_percent: 80      # either window at or above this stops new work
  dev-laptop:
    usage_ceiling:
      max_used_percent: 95
```

## Goals

- A status-line segment shows 5-hour and weekly usage, with a reset countdown, and appears
  only when the data is present.
- A top-level `hosts:` config block: entries keyed by label, each with an optional glob
  `pattern` and per-host settings, matched against the effective session hostname.
- On a host whose ceiling is crossed, the session stops taking on new work:
  - prompts are refused, cron ticks and supervisor nudges included;
  - the running turn halts with a stated reason;
  - no handler forces the session to continue.
- Missing, stale or API-key-only data never stops a session, and the reason it did nothing
  is visible.

## Non-Goals

- Calling the undocumented OAuth usage endpoint for per-model weekly or extra-usage data. It
  needs the user's credential and is rate-limited.
- Moving `persistent_crons` job host selection into the new `hosts:` block. That is a
  possible follow-on (open question 4), not part of this plan.
- Restarting the running ccy supervisor session. Its code changes in this repository and
  reaches the running worker by hot-reload only.

## Tasks

### Phase 1: Ground truth

- [x] ✅ **Task 1.1** (vendored by Plan 00492 at `remote-docs/code.claude.com/docs/en/statusline.md`, one unlisted fake swapped and recorded in its provenance): Vendor the status line docs page with `hooks-daemon remote-docs add`.
  Record in `CLAUDE/Architecture/StatusLine.md` that `rate_limits` is now read.
  Blocked: `remote-docs add https://code.claude.com/docs/en/statusline` refuses the page
  (its content matches the `session-uuid` sensitive-content pattern; nothing written).
  StatusLine.md records the read and the URL; the vendoring needs an owner decision.
  **Owner ruling (2026-10-05):** unblocked by the fake-values registry plan `docs-fake-values-registry`: the page is vendored
  with unlisted fakes swapped for listed ones, recorded in its provenance — see
  [OWNER-RULINGS-261005.md](../Completed/00483-threat-model-conformance-audit/OWNER-RULINGS-261005.md) (D1). Unblocked: Plan 00492 landed the registry and vendored the page.
- [x] ✅ **Task 1.2** (merged ee58adb7c): Capture real Status payloads into test fixtures: a main thread with
  data, before the first response (absent), a subagent or `--agent` thread, and integer and
  fractional percentages. Establish whether subagent threads carry `rate_limits`.

### Phase 2: Usage snapshot and status line segment (TDD)

- [x] ✅ **Task 2.1** (ee58adb7c; `core.data_layer.latest_usage()`, mirrored to
  `usage-snapshot.json` in the daemon's untracked dir): Keep the latest snapshot from each Status event: window, percentage,
  `resets_at` and when it was seen. Hold it per session in daemon state and persist it
  host-wide, so a fresh daemon or a session that has not yet rendered can read it. Treat a
  window past its `resets_at` as absent.
- [x] ✅ **Task 2.2** (ee58adb7c; `usage_indicator`, seen live as
  `5h 67% (3h 19m) · 7d 84% (4d 23h)`): A status-line usage segment, for example `5h 13% (3h 20m) · 7d 3%`, with
  colour thresholds. Hidden when there is no data. Options for the layout and the warning
  level.
- [x] ✅ **Task 2.3**: When a ceiling applies to this host, the segment also shows it (for
  example `⛔ 80%`), so a session can see the line it is working under. One figure when both
  windows share a limit, else labelled per window (`⛔ 5h 80% 7d 95%`); plain text, shown
  only beside usage chips.

### Phase 3: Host configuration (TDD)

- [x] ✅ **Task 3.1** (merged; `HostConfig` and `UsageCeilingConfig` in `src/claude_code_hooks_daemon/config/models.py`): The top-level `hosts:` model. Keys are labels; `pattern` is an
  optional `fnmatch` glob defaulting to the label. Validation, an example config, and a
  `config-changes` manifest entry. Matching reuses Plan 00470's effective hostname reader
  and `hostname_matches`.
- [x] ✅ **Task 3.2** (merged; `utils/host_usage_ceiling.py`,
  `resolve_host_usage_ceiling()`; lowest matching ceiling wins per window): Resolve the
  settings for a session: which entries match, and how several matches combine (open
  question 2).

### Phase 4: The usage pause (TDD)

The owner's rulings set the protocol:

- **Pause**: crossing the ceiling pauses the session; it does not end it.
- **Crons**: all crons stop, and one new cron resumes the session when the usage is
  expected to have cleared, that is when the 5-hour or weekly window resets.
- **Compact**: on stopping, the supervisor issues a compact that explicitly does NOT
  continue, leaving only the resume cron. Resuming then does not pay the uncached-context
  penalty of a large conversation.

A hook cannot create or delete crons itself (`CronCreate`/`CronDelete` are model tools), so
the daemon directs the model and then verifies what it did.

- [x] ✅ **Task 4.1** (merged 506fd3f5e): Pause entry. At or above the ceiling, the `UserPromptSubmit` gate
  refuses the incoming work, cron ticks and supervisor messages included. It delivers the
  pause directive instead: delete every cron (the failsafe and declared jobs included),
  create ONE recurring `*/10 * * * *` resume cron (it names no clock time, so no host time
  zone can misplace it; ticks before the resume time are dropped at no cost), then stop. The directive names the window, its
  percentage, the ceiling and the resume time. The resume time is the latest `resets_at`
  among the windows over the ceiling, plus a small margin.
- [x] ✅ **Task 4.2** (merged 506fd3f5e). Owner ruling, round 4: subagents are never denied
  or halted. Running ones finish, the main thread winds them up, and no new ones start
  (`Agent`/`Task` denied). A subagent over the ceiling still starts the pause. The main thread
  may also use `ToolSearch`, `SendMessage` and `TaskStop`. During the pause, the `PreToolUse`
  gate allows only `CronList`, `CronDelete` and `CronCreate`. Any other tool is denied, with `continue: false` and a
  `stopReason`, so a turn already running halts at its next tool call. Prerequisite:
  `PRE_TOOL_USE_SCHEMA` in `core/response_schemas.py` does not allow a top-level `continue`
  or `stopReason` today (`additionalProperties: False`). The schema, the response formatter
  and the vendored hooks contract need extending first (found by the Plan 00480 fact-check
  experiment).
- [x] ✅ **Task 4.3** (merged 506fd3f5e): Pause exit is verified. Stop is allowed once the Stop payload's
  `session_crons` holds exactly the one resume cron; otherwise the directive is repeated,
  as `cron_stop_enforcer` already does for declared crons. Every handler that forces
  continuation stands down during the pause: `handlers/stop/auto_continue_stop.py`, which does
  both unattended-mode Stop blocking and stop-explanation re-entry, plus
  `cron_stop_enforcer` and `cron_subagent_stop_enforcer`.
- [x] ✅ **Task 4.4** (merged 506fd3f5e): Start from `utils/cron_pause.py`. It is the existing session-scoped,
  TTL-bounded pause for declared crons, set by the `hooks-daemon cron-pause` CLI and honoured
  by the cron enforcers. Reuse or extend it rather than adding a second pause mechanism.
  Nothing re-arms the crons while paused. `persistent_cron_assertor` and
  the failsafe-cron advisors stay quiet, including on the compact's SessionStart, and the
  pause is recorded in a durable marker the daemon reads.
- [x] ✅ **Task 4.5** (merged; record `src/claude_code_hooks_daemon/utils/usage_pause.py`,
  `<session>.usage-paused` in the context sidecar; supervisor `_usage_pause_outcome`; live
  worker reloaded cleanly): The supervisor compact, in this repository. The supervisor is
  `.claude/ccy/claude-supervise.py`, tested under `tests/unit/supervise/`, with its
  injection rules in `CLAUDE/development/CcySupervisor.md`. It already decides every
  `/compact`, `continue` and `/goal` injection.
  - **Daemon side**: the daemon records the pause state (reason and resume time) where the
    supervisor already reads daemon state, such as the `<session>.compacting` record.
  - **Supervisor side**, built TDD:
    - once the pause is recorded and the session has stopped, inject ONE `/compact` whose
      instruction is to do nothing until the resume cron fires;
    - inject no `continue` or goal nudges while paused;
    - resume normal behaviour when the pause lifts.
  - **Rollout**: verify the change on a branch, then apply it by the worker hot-reload in
    `CcySupervisor.md`. The running supervisor session is never restarted.
- [x] ✅ **Task 4.6** (merged 506fd3f5e): Resume. When the resume cron fires, the gate re-reads usage. A window
  past its `resets_at` reads as absent, so a snapshot from before the reset cannot keep
  the session paused. Then:
  - below the ceiling: lift the pause, re-establish the declared crons, and continue the
    active work;
  - still over the ceiling (for example the weekly window): schedule the next resume cron
    and stop again.
- [x] ✅ **Task 4.7** (merged 506fd3f5e): Data safety. No snapshot, or no `rate_limits` at all, never pauses a
  session, and a debug log line records why. A paused session shows `⏸ usage` and its resume
  time in the status line.
- [x] ✅ **Task 4.8**: Acceptance tests. Run a live probe with a synthetic snapshot above the
  ceiling through the whole cycle: pause directive, cron set reduced to the resume cron,
  stop allowed, resume tick lifts the pause.
  - Handler cycle: every step passed in an isolated in-process harness with synthetic
    sessions
    ([report](subagent-reports/261002-p479-acceptance-sonnet.md)).
  - Daemon chain: `tests/integration/test_usage_pause_daemon_chain.py` (merged; 17 tests)
    runs the whole cycle through `controller.process_request`. The responses validate
    against the schemas, and the halting deny carries `continue: false` and `stopReason`.
    Other deny handlers do not drop the halt.
  - Residual: real `CronDelete`/`CronCreate` calls are verified only through the Stop gate's
    reading of `session_crons`. The first real pause on a host with a `hosts:` ceiling
    exercises them.

### Phase 5: Docs and release

- [x] ✅ **Task 5.1**: Write the configuration docs, the handler guidance, and a release note.

### Phase 6: The owner's override, after the first real pause

The first real pause showed a gap: the owner's override (`usage-pause clear`) suppressed the ceiling silently until
the breaching window's reset. On 2026-10-08 it was written at 80%. Usage then rose unobserved to the account's hard
limit, and three working agents died mid-task on HTTP 429. The behaviour matches the docs. The gap is the absence of a
feedback loop.

- [x] ✅ **Task 6.1**: Make an active override visible. While an override is in force and any window is over the
  ceiling, each prompt carries a short context naming the window, its percentage and the override's end. The status
  line shows an `override until HH:MM` chip. This changes no decision, so it is not an owner question.
  Done, merged at `c19f072db` after two review rounds ([report](subagent-reports/261010-task-6.1-visible-override-sonnet.md)):
  one marker reader (`read_usage_override`), `override_notices` on each prompt (guarded, so a usage-read failure
  never denies), and the chip (red over the ceiling, yellow under it, `override (end unknown)` for an unreadable
  marker). Release note 012. The pause-chip test in `test_usage_indicator.py` now fails
  the read for the pause record alone and asserts `is None` (Phase 9 branch).
- [x] ✅ **Task 6.2** (`882656a6a`, `2cfbfce74`; release note 180;
  [report](subagent-reports/261205-python-developer-t62.md); done as below: `usage_backstop` block, default 95%,
  pauses through the override; a `/compact` prompt is never held; the resume lift under an override carries the
  Task 6.1 notice; an unreadable marker keeps its no-end behaviour, recorded here, and cannot suppress the backstop)
  (reopened: the owner's later answer in the hooks-daemon team's question 1 chose option 1, a hard
  backstop at 95% of either window that pauses even under an override, "but I think we need to allow compact
  through". It replaces their earlier option B relayed through lts-ops): A backstop the override cannot suppress.
  The backstop pause must let the compaction before the limit (Phase 9) and a supervisor compact through, so a
  session can still compact while it is held. Also covered the resume
  tick under an override, which lifts the pause without the Task 6.1 notice (the next ordinary prompt carries it).
  And an unreadable override marker: it counts as an override with no end, so it never expires while the file stays
  unreadable (existing behaviour on main; Task 6.1 makes it visible but does not change it).

### Phase 7: A single-thread cutoff below the pause (#104)

- [x] ✅ **Task 7.1** (`2e8156eeb`, `ff35be5f4`, merged in PR #393; release note 169;
  [report](subagent-reports/261204-python-developer-opus-t71.md)): Deny new sub-agent and background spawns
  at a usage threshold below the pause, and tell the main thread to wind up. Owner decided: on by default for
  every installation at 97% of either window (hooks-daemon team question 2, option 3, replacing the earlier
  95%), overridable per window by a project, background `Bash` included, cleared by the override. Proposal and
  the decision: [SINGLE-THREAD-CUTOFF.md](SINGLE-THREAD-CUTOFF.md). Built as the `usage_spawn_cutoff` handler
  and config block (per-host block under `hosts:`), with a `🧵 no spawns` status-line marker.

### Phase 8: Re-evaluate a pause before its resume time (#132)

A session paused on one token's 7-day window was restarted on another token. It stayed paused for the old window's
reset, about 2.5 days away. The status line showed `⏸ usage 23:02` beside a 7d reading of 19% under an 80% ceiling.
The usage snapshot is refreshed from `rate_limits` on every status-line render, so the daemon already held the new
account's reading. But `_resume` drops every tick before `resume_at` unread. A held real prompt does re-check
(`_hold_or_lift`), but an unattended paused session gets none: the supervisor sends nothing and the resume tick is the
only automated prompt left.

- [x] ✅ **Task 8.1** (merged `9a0eb8088`, shipped in v3.71.0; `_early_tick` in
  `handlers/user_prompt_submit/usage_pause_gate.py`, tests in `test_usage_pause_gate.py`): An early resume tick consults the current snapshot, which costs no model turn:

  - a **fresh** reading (every limited window's `observed_at` recent) under the ceiling lifts the pause;
  - a fresh reading still over the ceiling re-bases the record on that reading's reset when it differs, and otherwise
    drops the tick as today;
  - a stale or missing reading drops the tick as today.

  TDD: a red test reproducing the token-change case first. The token label is not used: the daemon sees only a
  host-wide last-launch file, not a per-session identity.

### Phase 9: Compact before the account limit (owner request, 2026-12-04)

Owner request, relayed by the coordinator on 2026-12-04: "when a session is
approaching usage limit, we must ensure it gets compacted before it runs out -
otherwise we end up with a 500k cold cache session which is very expensive to
resume".

The prompting case: a session hit the account's weekly limit with a large
context and stayed down overnight, so resuming it costs a full re-read of an
uncached context. Phase 4 already compacts at a pause, but only at a CEILING
configured under `hosts:`. With no ceiling configured, or when the limit
arrives first, nothing compacts. A compaction is itself a model call, so it is
impossible once the limit is reached: it has to run while head-room remains.
Plan 00523 answers the rate-limit menu after the fact and Plan 00603 compacts
on context size after ten minutes of true idle; neither is keyed to usage.
(Dedupe: 00479 owns the usage snapshot and the pause; 00603 and Plan 00152's
red band own the safe-point rules; 00452 Task 4.5 shares the cold-cache
motive.)

Design:

- **Trigger.** Either window (`five_hour`, `seven_day`) at or above a
  pre-limit threshold, read from the Phase 2 usage snapshot. The threshold is
  set lower than any ceiling and lower than the hard limit by a margin that
  still pays for a compaction.
- **Worth it.** Only a context above a floor is compacted (reuse
  `CCY_IDLE_COMPACT_MIN_TOKENS`, default 100,000 tokens). A small context
  costs little to resume cold.
- **Once per window.** At most one pre-limit compaction per session per window
  reset, recorded so a restart does not repeat it.
- **Safe point, never mid-work.** The supervisor injects `/compact`, and it
  does so only at a turn boundary once output has settled. That is the
  red-band rule from Plan 00152, not 00603's ten-minute idle, because a
  session burning toward a limit may never be idle that long. It is never
  injected while a tool call, a sub-agent or a background task is running, or
  while the input box holds text. The compaction continues the work; the pause
  compaction of Task 4.5 is the one that stops.
- **Both sides.** The daemon decides that a compaction is due and records it
  in the context sidecar the supervisor already reads (as Task 4.5 records the
  pause). The supervisor decides when it is safe to inject.

Tasks (TDD, red test first in each):

- [x] ✅ **Task 9.1** ([report](subagent-reports/261204-task91-usage-rise-opus.md)): Ground truth. From transcripts and the usage snapshot
  history, measure how fast each window rises near the limit for a busy
  session (points per hour), per account (an account with a small allowance
  rises faster), to size the default margin. Confirm what the
  session can still do once a window reads 100%: whether a `/compact` is
  refused or counted, and what Plan 00523's menu shows. Found:

  - No usage history is kept; the rates come from four recorded limit hits.
  - Account A's 5-hour window rose 34 points per hour on average, and about 50
    in the hour before the limit. The weekly window rose 1 point per hour or
    less.
  - At 100% every request, `/compact` included, is refused until the reset.
  - A compaction costs about 1 to 3 points warm.

  This measurement first set the defaults at 80% for the 5-hour window and 90%
  for the weekly window. The owner overrode both: the defaults are 97% on both
  windows (see the owner override under Task 9.6).

- [x] ✅ **Task 9.2** (`b39d69a1d`; release note 163): Daemon:

  - A top-level `usage_compaction` config block: on by default, `five_hour`
    97, `seven_day` 97 (the owner override, Task 9.6), an optional
    `threshold_percent` for both, and `min_context_tokens` 100,000.
  - A pure function `core/usage_compaction.py` `pre_limit_compaction_due`.
  - The status-line context sidecar (`handlers/status_line/context_sidecar.py`)
    writes `compact_before_limit` (`window`, `used_percent`, `resets_at`,
    `trigger`, and `minutes_to_limit` when projected) or null.

  A missing, stale or malformed reading is never due (Task 4.7's rule).

- [x] ✅ **Task 9.3** (PR 377, merge `e61ca2cb5`): Supervisor: read the record, inject one continuing
  `/compact` at the next safe point under the rules above, and mark the record
  done. Inject nothing while a pause (Task 4.5) is in force; the pause owns
  that compaction.

- [x] ✅ **Task 9.4** (`b39d69a1d`, in `pre_limit_compaction_due`): Interaction
  with a configured ceiling. When a host ceiling is at or below the pre-limit
  threshold for a window, the pause path (Phase 4) compacts and this one
  stands down for that window. A threshold above a ceiling is not an error:
  the pause simply comes first.

- [x] ✅ **Task 9.5** (`d207b6d82`; release note 166): Status line marker for
  "compaction due before the limit". `⏳ compact 7d 98%` (or `~12m` when the
  projection tripped it) ends the usage segment, computed in
  `usage_indicator.py` from the same `pre_limit_compaction_due`; explained by
  `status-line-explained`; documented in `CLAUDE/development/CcySupervisor.md`.
  No config option, so no `config-changes` entry.

- [x] ✅ **Task 9.6** (the coordinator's suggestion, adopted; merged in PRs
  376, 388 and 392): per-account rise.

  - [x] Append each usage change to a bounded JSONL history, keyed by the weekly
    reset time, which tells accounts apart without naming them
    (`UsageTracker._persist_locked`; see the Task 9.1 report). Done in
    `69505217b` (release note 167): `usage-history.jsonl` beside the snapshot,
    2,000 lines, changes only.
  - [x] Seed `UsageRiseMeter` from that history after a daemon restart. Done in
    `91a9e871f` (release note 168): the first `projected_minutes` call per meter
    reads the history's tail (64 KiB), keeps this account's lines (same
    `weekly_resets_at`) inside the 30-minute lookback, and feeds them through
    `observe`; a missing or torn history seeds nothing.
  - [x] Add a second trigger: the projected time to the limit at the recent rate
    is under 20 minutes. Whichever trigger fires first wins. Done in PR 376:
    `UsageRiseMeter` (an in-memory, lock-guarded record of recent readings, so
    it starts empty after a daemon restart), `usage_compaction.projected_minutes`
    (default 20; 0 disables) and `projection_floor_percent` (default 80), and
    `trigger` / `minutes_to_limit` in the sidecar record. Any host ceiling on a
    window owns it for the projection; unchanged readings are stored at most every
    30 seconds; a fall, or a rise of over 25 points, restarts a window's samples
    (another account sharing the reset time). After a restart the meter is
    seeded from the persisted history (the bullet above).

  A small-allowance account or a burst of sub-agents climbs faster than a
  fixed percent allows for.

  **Owner override of the thresholds.** The owner said, relayed by the team
  coordinator on 4 Dec: "90% is way too soon. 10% of ultra is a lot, its not
  clear how much but I'd imagine this should kick in at 97% or someth9ing liek
  that". That is the source of 97% on both windows, replacing the earlier 80% and
  90% split from Task 9.1.

Owner question 7 (below) is resolved: on by default; 97% of both windows, by the
owner override above.

## Open questions for the owner

1. **Resolved (owner)**: pause, then resume through a scheduled cron at the predicted reset,
   with a supervisor compact before it (Phase 4).
   **Coordinator call (2026-10-05, under the owner's "go with the clear winners" instruction):** Q2 lowest ceiling wins; Q3 one number with per-window overrides; Q4 fold cron host lists into the `hosts:` block at the next major, keeping the old form working until then. Q2 to Q4 resolved; not owner rulings.

2. **Resolved (coordinator call)**: several matching entries: being built with the recommended default, the lowest
   ceiling wins, as the safer choice. The owner can overrule it with first match in file
   order.

3. **Resolved (coordinator call)**: one threshold or one per window: being built with the recommended default.
   `max_used_percent` applies to both windows, with optional `five_hour` and `seven_day`
   overrides.

4. **Resolved (coordinator call)**: folding `persistent_crons` host selection into the `hosts:` block at the next major, with the old form working until then.

5. **Resolved (owner)**: option (b), via the hooks-daemon team's question 1: a hard backstop at 95% of either
   window that pauses even under an override, "but I think we need to allow compact through". Built in Task 6.2.
   The unreadable-marker no-end behaviour (an override that never expires while the file stays unreadable) is left
   as it is: it fails toward not pausing below the backstop, and the backstop now bounds the harm. Question as asked:
   should anything pause a session through the owner's override? Options:

   - (a) No change. The override holds to the window's reset. Task 6.1's warnings are the only feedback.
   - (b) A hard backstop, for example 95%, that pauses even under an override. Recommended: it keeps the head-room
     for in-flight agents that the hard limit takes away.
   - (c) Re-arm when usage rises a set number of points above the level recorded at clear time.
   - (d) Scope the override to the windows that were breaching when it was written.

   A related open fact: the live seven-day reset (2026-10-11 08:02) differed from the reset the override trusted
   (2026-10-09 23:00). Whether the provider's window moves, and so whether the override should re-read `resets_at`, is
   unconfirmed.

6. **Open (owner)**: the single-thread cutoff (#104): default on or opt-in, the window and threshold, which
   spawns count, its interaction with the override (decide with question 5), and a status-line marker. Listed in
   [SINGLE-THREAD-CUTOFF.md](SINGLE-THREAD-CUTOFF.md).

7. **Resolved (owner's own words, read by the coordinator)**: Phase 9's
   default. The request says a session approaching the limit "must" be
   compacted before it runs out, so it is on by default for every session, at
   97% of either window, with the 100,000-token context floor. The 97% is the
   owner's override of the earlier 90% ("90% is way too soon. 10% of ultra is a
   lot, its not clear how much but I'd imagine this should kick in at 97% or
   someth9ing liek that", relayed by the team coordinator on 4 Dec). The rise is
   measured per account, not as one estate figure, because an account with a
   small allowance climbs faster than a fixed percent allows for.

## Success Criteria

- [x] The status line shows 5-hour and weekly usage from live payloads, and shows nothing
  for a session without the data. Seen live (Task 2.2); the no-data case is tested.

- [ ] A session on a host whose entry sets `max_used_percent: 80` pauses once a window
  reaches 80%:

  - it refuses new work and halts the running turn;
  - it ends with only a resume cron scheduled for the window's reset;
  - it resumes on that tick.

  A session on a host with no entry is unaffected.

  Verified through the daemon chain with a synthetic host
  (`tests/integration/test_usage_pause_daemon_chain.py`, Task 4.8). Still unobserved: a real
  session on a configured host making real `CronDelete`/`CronCreate` calls. Owner ruling D8
  (2026-10-06, [OWNER-RULINGS-261006.md](../Completed/00483-threat-model-conformance-audit/OWNER-RULINGS-261006.md)):
  dogfood it in this repository's own always-on session, on its datacentre VM, at 80%. This
  supersedes the earlier rule that this repository's config never carries a ceiling. The
  entry is keyed by the role alias `cchd-sdlc-runner` (owner, same day: a session's alias
  supersedes its hostname), not by the VM's real name, which stays out of the public config.
  The alias goes in the gitignored `.claude/ccy/ccy.env.local` on this VM
  (`export HOOKS_DAEMON_HOSTNAME=cchd-sdlc-runner`), which ccy 3.80+ sources after `ccy.env`.
  Owner ruling (same day): that file is written by IaC only, never by an agent, so the copy
  the coordinator had written was removed. The alias, and with it this check, waits for IaC
  to write the file; it then takes effect at the next ccy launch, and also makes this session
  the `issue-sdlc` cron's host. Live since the 2026-10-06 host reboot: the session after it
  has `HOOKS_DAEMON_HOSTNAME=cchd-sdlc-runner`, and the stop enforcer demanded the
  host-limited `issue-sdlc` cron, which was created. On 2026-10-09 the owner renamed the alias
  to `github-softwaredev-lifecycle-unattended`.
  **First real pause, 2026-10-08 14:52 UTC**
  ([report](subagent-reports/261010-p479-first-real-pause-sonnet.md)):

  - The seven-day window reached 80% and the gate denied tools: step one is observed. The session made no cron calls
    before the owner cleared the pause seven minutes later, so the cron swap (step two) is still unobserved. The
    only cron call after the clear was one `CronList`, which found the declared crons still in place.
  - The owner then lifted the pause with `! bin/hooks-daemon usage-pause clear`, so the resume tick was not observed.
  - On 2026-10-10 at 09:35 UTC the gate lifted a later pause by itself, on an `issue-sdlc` tick: it re-read usage,
    found it back under the ceiling, and released the session about 22.5 hours before the pause's recorded resume
    (2026-10-11 08:02). So an early lift on falling usage is observed; a lift at the resume time is not.
  - Task 6.1 (an active override made visible) has since landed.

  **Blocked on an external event.** Every task is done. Two things are left unobserved, both in
  this repository's always-on session after it reaches 80% of a window, which no agent can cause:

  - the cron swap, which needs the pause left uncleared until the session stops;
  - the lift at the resume time, which needs the pause to run to its reset. The Phase 8 re-check
    can pre-empt that by lifting early on falling usage, as it did on 2026-10-10.

  Ticked from that session's transcript when they happen.

- [x] Missing or stale usage data never stops a session (Task 4.7; acceptance step 6 and the
  chain test).

## Delivery & Milestones

- Plan filed with the owner's host-first and pattern rulings.
