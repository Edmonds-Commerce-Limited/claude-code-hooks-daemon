# Plan 00479 Task 9.1: how fast usage rises near the limit, and what a pre-limit compaction needs

Read-only investigation, 2026-12-04. Accounts are named A, B, C. No account names, tokens or host names appear here.

## Summary

- **No percentage time series exists on this machine.** The daemon keeps one snapshot, overwritten in place. The daemon log is a 1,000-record in-memory ring that spans minutes. Nothing else records `rate_limits`.
- **The rise rate comes from limit-hit timestamps in the transcript.** On account A the five-hour window went from 0% to 100% in 2 h 58 min, an average of 34 points per hour. Weighting by the session's own spend, the last hour before the limit was about 50 points per hour.
- **At 100%, a `/compact` cannot run.** Every model request is refused until the reset. Plan 00523 records a supervisor `/compact` failing at a weekly limit.
- **A compaction is cheap.** It costs about as much as two or three ordinary main-thread calls. On account A's small five-hour window that is at most about 3 points if the cache is warm, and at most about 17 points if it is cold.
- **90% is too late for the five-hour window on a small-allowance account; it holds for the seven-day window.** Recommended defaults: `five_hour` 80%, `seven_day` 90%. Details are in section 5.

## 1. What usage history exists

| Source                                                                                                                      | What it holds                                                                                                                                                                                                                             | Time series?                      |
| --------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------- |
| `untracked/usage-snapshot.json` (`UsageTracker._persist_locked`, `src/claude_code_hooks_daemon/core/usage_snapshot.py:305`) | Only the latest reading, replaced atomically. Now: `{"seven_day": {"used_percentage": 1.0, "resets_at": 2026-12-11 06:00 UTC, "observed_at": 2026-12-04 08:56 UTC}}`                                                                      | No                                |
| `bin/hooks-daemon logs`                                                                                                     | An in-memory ring of 1,000 DEBUG records, a few minutes long. It contains `StatusLine raw hook_input` lines with `rate_limits`. All 7 hits read `seven_day` 1%, with no `five_hour` key                                                   | No (minutes)                      |
| `untracked/logs/hooks/verdicts.jsonl` (10 MB, since 2026-12-03 14:32)                                                       | 374 `usage-pause-gate` verdicts, all `allow`. No percentages                                                                                                                                                                              | No                                |
| Usage-pause records (`<session>.usage-paused` / override in `untracked/context-sidecar/`)                                   | None present now. This host has no ceiling configured, and the gate logs "no usage ceiling for host ..., not pausing"                                                                                                                     | No                                |
| `untracked/limit-events.json`                                                                                               | 2 `quota_auto_resume_fired` events: 2026-11-26 01:51 and 06:50 UTC                                                                                                                                                                        | Event times only                  |
| `untracked/supervise/decision.log` (ccy supervisor)                                                                         | 10 launches between 2026-11-25 and 2026-12-02. "rate-limit dialog answerer: INERT" on every launch. Compaction, continue and goal injections. No usage values                                                                             | No                                |
| Transcript `/root/.claude/projects/-workspace/897a829a-….jsonl` plus 234 sub-agent transcripts (467 MB, 2026-11-25 to now)  | 11 `isApiErrorMessage` records with `error: rate_limit`. 20 `compact_boundary` records with pre/post tokens and duration. Per-call `usage` for 15,907 deduplicated API calls. The 6,190 `api-request` records carry no rate-limit headers | Limit-hit events plus token usage |
| Earlier transcripts (October, cited in `subagent-reports/261010-p479-first-real-pause-sonnet.md`)                           | Gone from this container. Only that report's quoted readings remain                                                                                                                                                                       | Two points                        |
| `/root/.claude/telemetry`, `/root/.claude/cache`                                                                            | Empty, or only the changelog                                                                                                                                                                                                              | No                                |

Limit hits in the transcript (UTC):

| Time        | Message                                                                                 |
| ----------- | --------------------------------------------------------------------------------------- |
| 11-26 00:37 | "You've hit your 5-hour limit · resets 1:50am" (repeated at 00:48, 00:58, 01:30, 01:48) |
| 11-26 01:51 | "Usage limit reset · Continuing automatically"                                          |
| 11-26 04:48 | "You've hit your 5-hour limit · resets 6:50am" (repeated at 04:58, 05:48, 06:48)        |
| 11-26 12:45 | "You've hit your weekly limit · resets Nov 30, 6am"                                     |

After the weekly hit, the session produced nothing until the ccy relaunch on 11-27 06:14.

### Attribution to an account

The host-wide file is `~/.claude/.last-launch.conf`. `account_display.py` reads `LAST_TOKEN="…"` from it. I did not open it. It is a single file, rewritten at each ccy launch (mtime 2026-12-02 09:58, the last launch in `decision.log`), and it keeps no history. Neither the snapshot nor any log records which account a reading came from. So no historical reading can be attributed by name.

Accounts can still be told apart by the window reset anchors:

- **Account A**: the weekly limit was hit on 11-26 with a reset of Mon 11-30 06:00. Its five-hour resets were 01:50 and 06:50, one chain.
- **Account B**: the session worked normally from 11-27 onward, before A's weekly reset, so the 11-27 launch ran on a different account.
- **Account C** (the current one, possibly the same as B): its seven-day reset is Fri 12-11 06:00, which does not fit A's Monday 06:00 weekly anchor. Its Status payload carries no `five_hour` window at all.

The `resets_at` anchor is a usable account fingerprint that needs no secret.

## 2. Rise rate near the limit

Spend below is the session's own API-equivalent cost, computed from per-call `usage` at list prices (Opus 5/6.25/0.5/25, Sonnet 3/3.75/0.3/15 USD per M tokens for input/cache-write/cache-read/output). It is a relative weight only, not the plan's internal metric.

**Account A, five-hour window.** These are hard figures from the timestamps:

| Window | Start (= reset − 5 h)                 | Hit 100%               | Elapsed      | Mean rise |
| ------ | ------------------------------------- | ---------------------- | ------------ | --------- |
| W1     | 11-25 20:50                           | 11-26 00:37 or earlier | ≤ 3 h 47 min | ≥ 26 pp/h |
| W2     | 11-26 01:50 (auto-resume fired 01:51) | 11-26 04:48            | 2 h 58 min   | 34 pp/h   |

Near the limit, assuming the window rose in proportion to this session's spend:

- **W2.** The final 58 minutes carried 9.7 of 18.8 spend units, about 52%. That is roughly 50 pp in the last hour before the limit.
- **W1.** Its spend was concentrated in 21:50–23:50 (25.7 of 26.3 units), roughly 50 pp/h. The session compacted at 23:44 and the next request (00:37) was refused. So W1 probably reached 100% shortly after that compaction, which was the last call to succeed.

**Caveat: the window is account-wide.** In two earlier five-hour spans (11-25 10:50 and 15:50) this session spent 53 and 51 units without hitting the limit. W1 and W2 hit it at 26 and 19 units. So either other consumers shared account A's window on 11-26, or the account changed at the 11-25 16:48 relaunch. Either way, the 100 points in W2 took under 3 hours. That is the figure that sizes the margin, whoever consumed it.

**Account A, seven-day window.** There is no rate data. The weekly limit was hit at 12:45 on 11-26. In the preceding ~24.5 h this session spent 191 units.

**October, account unknown, seven-day window** (from the first-real-pause report):

- The window read 80% at 10-08 14:52.
- Sub-agents got weekly-limit 429s from about 10-09 22:30.
- That is 20 pp in at most 31.6 h, a lower bound of 0.63 pp/h. The real crossing time is unknown.

**Account C, seven-day window, now.**

- The window reset at 12-04 06:00. By 08:56 it read 1%, while this session spent 65 units, about 22 per hour.
- That is ≤ 0.35 pp/h, with a large allowance.
- No `five_hour` window is reported for C.

**Busiest rolling hour of this session** (any account): 103 units, at 12-02 17:22. If that hour had run on account A's W2-sized window, it would have used more than the whole window. Rises well above 50 pp/h are possible on a small allowance.

**Not enough history for:**

- per-account rates for more than one account on the five-hour window;
- any measured seven-day rate near 100%;
- the true pp/h, as opposed to a rate inferred from spend.

### Smallest instrumentation to gather it

In `UsageTracker._persist_locked` (`core/usage_snapshot.py:305-322`), right after `_write_state_file`, append one JSONL line to `{daemon_untracked_dir}/usage-history.jsonl`.

- **When.** That point already runs only when a percentage or reset changes, or when the heartbeat elapses. So the history is change-driven at no extra cost.
- **Fields.** `observed_at`, `session_id` (from the Status event), and each window's `used_percentage` and `resets_at`. Add an account key: the seven-day `resets_at` modulo 604,800 (the weekly anchor), and optionally a short salted hash of the `.last-launch.conf` mtime. Never the token name.
- **Bound.** Keep 14 days, or truncate to the last N = 20,000 lines on write.
- **Reporting.** A `hooks-daemon usage-history --rate` subcommand could print pp/h per window per anchor over the last 30/60 minutes.
- **Reuse in Phase 9.** Task 9.2 could use the same file to make the threshold rate-aware (see section 5).

## 3. What happens at 100%

- **Every model request is refused.** In the transcript, each request between a hit and its reset returned `error: rate_limit` and a synthetic assistant message with zero tokens. That includes scheduled-task fires, for example at 00:48, 00:58 and 01:30. The session did nothing until "Usage limit reset · Continuing automatically" at 01:51.
- **A `/compact` is a model call, so it is refused.** It is not deferred or counted. Plan 00523, Phase 2b, records the owner seeing a session at its weekly limit get `/compact` and `continue` typed by the supervisor every 5 minutes, "each failed with 'You've hit your weekly limit · resets <time>'". Task 2b.2 therefore made a hard-limit pause inject nothing, not even the usage-pause `/compact`. This transcript has no supervisor `/compact` attempt inside a limited period.
- **What Claude Code shows** (vendored `remote-docs/code.claude.com/docs/en/interactive-mode.md`, "Wait for a usage limit to reset", lines 750-805):
  - A subscription session waits in place with "Usage limit reached · limit resets …", then auto-continues at the reset. This is what happened here at 01:51 and 06:50.
  - It stops auto-continuing after three continuations.
  - It does not start a wait on its own when the reset is more than 24 h away. A weekly limit can reset days out, so Claude Code instead opens the usage-limit options menu (`/rate-limit-options`, "Wait here, then continue automatically").
  - Plan 00523 Phase 1, the live capture of that menu, is still open. The supervisor's answerer was INERT on every launch here, because no `hooks-screen` binary was found.
- **Consequence for Phase 9.** Resuming after a five-hour hit means at least the time left to the reset. Here that was 74 and 122 minutes, longer than the 1 h cache TTL in the request's `cacheControl`. The context is therefore cold at resume for the five-hour window too, not only for the weekly one. Both windows justify the pre-limit compaction.
- **A side signal.** Claude Code itself skips prompt suggestions when "your account is close to or at its usage limit" (`interactive-mode.md:448`), so it has an internal "close" notion. Its threshold is not documented.

## 4. Cost of a compaction

From the 20 `compact_boundary` records in this transcript:

- `preTokens` is 111k–507k, median about 415k.
- `postTokens` is 11k–20k.
- `durationMs` is 33–86 s, median about 61 s.

The compaction request itself is not logged with `usage`. All 6,195 `api-request` records are `repl_main_thread`.

Estimate, Opus at list prices:

- Reading about 450k tokens from a warm cache plus about 15k output tokens is about 0.6 units. An ordinary main-thread call at that context size reads the same 450k for about 0.2–0.25 units, so a compaction costs about 2–3 ordinary calls.
- With a cold cache (450k cache-write) it is about 3.2 units.
- Against account A's W2 window, which reached 100% on 18.8 units of this session's spend (a lower bound on the window's size), that is ≤ 3 pp warm and ≤ 17 pp cold.
- Against the 51–53-unit spans that did not hit the limit, it is ≤ 1.2 pp warm and ≤ 6 pp cold.
- An injected compaction at a turn boundary in a busy session follows a call made seconds earlier, so the cache is warm. Plan on about 1–3 pp.

## 5. Recommended threshold and margin

The margin must cover three things:

- the wait for a safe point (the end of the turn in flight, with sub-agents and background tasks settled, per the red-band rule);
- the compaction, which takes about 1 minute and costs about 1–3 pp;
- some slack for spend that started before the trigger but lands after it, such as sub-agents still finishing.

Assume a busy coordinator turn with sub-agents takes 10–15 minutes to settle. At the observed 50 pp/h on account A's five-hour window:

| Threshold | Margin | Time to 100% at 50 pp/h                                      | Enough?                                                                                                                 |
| --------- | ------ | ------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------- |
| 90%       | 10 pp  | 12 min, minus about 2 pp for the compaction, so about 10 min | No. A 10–15 min turn plus the compaction runs out. W1 shows the edge case: the compaction was the last call to succeed. |
| 85%       | 15 pp  | about 16 min                                                 | Marginal                                                                                                                |
| 80%       | 20 pp  | about 22 min                                                 | Yes, for the observed worst hour                                                                                        |

For the seven-day window, every observed rate is ≤ 1 pp/h (account C ≤ 0.35; October ≥ 0.63 lower bound). Ten points then lasts hours, so 90% holds there.

Compacting earlier costs little:

- Each window gets one compaction.
- The work continues after it (Phase 9 compacts and continues; it does not stop).
- The 20 pp that follow add perhaps 50–100k tokens of new context, against the 400–500k the compaction removed.

**Recommendation:**

- Default `threshold_percent: 90`, with the per-window override `five_hour: 80`. Equivalently, `five_hour` 80% and `seven_day` 90%. A single 90% default does not hold for the five-hour window.
- If one number is wanted for both windows, use 80%.
- **Optional refinement once the history in section 2 exists.** Fire when `(100 − pct) / rate_pp_per_min < settle_budget_min + 2` (for example a 20 min budget), with the fixed thresholds kept as a floor. Then a large-allowance account like C is not compacted early for no reason, and a small one is not compacted late.
- **Task 9.4.** A configured ceiling below 80% already wins through the pause path. With the five-hour threshold at 80%, the ordering stays "pre-limit compaction, then ceiling" for any ceiling of 85% or more.

## Gaps and blocked paths

- I did not open `.last-launch.conf`; it names the account. No guard blocks were hit.
- Rates inferred from spend assume the window rises in proportion to this session's spend. Other consumers of the same account make the real rate higher, not lower.
- I used no Plan 00523 Phase 1 capture; it does not exist yet.
