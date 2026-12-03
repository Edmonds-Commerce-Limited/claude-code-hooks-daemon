# Plan 00644 design: progressive disclosure for the CLAUDE.md `<hooksdaemon>` block

This document is the design input for Plan 00644. It was written before any code: the rule-table pipe fix shipped as PR #319, the owner then chose option R (the tiered block), which shipped as PR #322 and PR #333. The list-form and size-gate code on branch `claude-md-compact-rules-quick` (draft PR #321) was not taken and the PR was closed as superseded. Later sections are the design as written, not a status report; PLAN.md records what merged.

## 1. The problem in numbers

A client seat reported that the generated block is 517 lines and 106,878 characters, 73% of a 145,720-character CLAUDE.md that loads in every session.

The figures below were rendered with the real injector and counted with a real BPE tokenizer (section 3 gives the method and its limits).

| Block                                                                           | Characters | Tokens (cl100k) | Tokens (o200k) |
| ------------------------------------------------------------------------------- | ---------: | --------------: | -------------: |
| This repository's block on main (11 promoted handlers, 136 rule rows)           |    149,176 |          21,956 |         22,042 |
| Every library handler, nothing promoted: the client's configuration (157 rows)  |    129,252 |          14,158 |         14,240 |
| The client's own block (106,878 chars), scaled from the row above. **ESTIMATE** |    106,878 |    about 11,700 |              - |
| **Recommended design (section 6), every library handler**                       |     14,617 |       **4,082** |          4,132 |

**Characters overstate the problem.** By characters the rule table is most of the block. By tokens it is less dominant, because the alignment padding is long runs of spaces, and a BPE tokenizer packs a run of spaces into very few tokens. On the client's numbers the block is 73% of CLAUDE.md by characters but, as an ESTIMATE, about 55% by tokens. That estimate assumes the client's other 38,842 characters are prose at about 4 characters per token.

The block is still the largest single always-loaded cost, and it grows by one row for every rule added. Nothing measures or gates it today.

## 2. Telemetry: what exists and what it says

### 2.1 Sources in this repository

| Source                                                          | What it records                                                                                                                                | Window here              |
| --------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------ |
| `untracked/logs/hooks/verdicts.jsonl` (`hooks-daemon verdicts`) | One record per handler verdict: ts, session, event, tool, handler, verdict, **rule ID**, mode, overridden, synthetic.                          | 2026-11-28 to 2026-12-02 |
| `hooks-daemon block-report`                                     | Denies per handler, parsed from session transcripts, with promote/demote drift against `promoted_handlers` (thresholds 20 blocks, 3 sessions). | Transcripts on disk      |
| `hooks-daemon tool-report`                                      | Tool usage from transcripts. Not used here.                                                                                                    | -                        |

The verdict log is the better source: it carries the **rule ID**, so frequency can be decided per rule, not per handler. That matters because a handler such as `destructive_git` has 15 rules and only 2 of them fired.

### 2.2 This repository's numbers (verdict log, synthetic probe records excluded)

25,948 records: 24,150 behavioural, 1,719 synthetic (excluded), 334 denies. 74 of the denies are `R-FAILSAFE-CRON-BACKED-OFF`, which suppresses a cron tick and is never an agent's tool call, so it is left out below. That leaves **261 agent-facing denies across 27 rule IDs. 130 of the 157 rules were never denied in the window.**

| Rule ID                          |   Denies | In the block today as |
| -------------------------------- | -------: | --------------------- |
| R-SECRET-BASH-MENTION            |       54 | table row             |
| R-BASH-SAFE-MODE-PRELUDE-MISSING |       42 | table row             |
| R-FLAGGABLE-CONTENT-CHANNEL      |       27 | table row             |
| R-SED-FILE-MODIFICATION          |       20 | promoted prose        |
| R-PIPE-TO-TAIL / R-PIPE-TO-HEAD  |    8 + 5 | promoted prose        |
| R-LINT-FAILURE                   |       13 | table row             |
| R-SECRET-READ                    |       11 | table row             |
| R-GH-PR-VIEW-NO-COMMENTS         |       11 | table row             |
| R-SUBAGENT-CROSS-WORKTREE-WRITE  |       10 | table row             |
| R-SUBAGENT-FULL-QA               |       10 | table row             |
| R-WRITE-OUTSIDE-PROJECT-ROOT     |       10 | table row             |
| R-BRANCH-SUBAGENT-STOP-GUARD     |        9 | table row             |
| R-SUBAGENT-REPORT-TOO-LARGE      |        8 | table row             |
| 14 further rules                 | 1-3 each | mixed                 |

The top 6 rules account for 167 of the 261 denies (64%).

Of the 11 handlers promoted in this repository, 6 had no denies in the window: tdd_enforcement, sensitive_content, lsp_enforcement, comment_changelog, security_antipattern and error_hiding_blocker. Together they cost about 3,270 tokens of always-loaded prose. The three most-denied rules are all plain table rows.

### 2.3 What the data cannot tell us yet

1. **Sessions are not distinguishable.** Every agent-facing deny carries the same session ID, because sub-agents log under their parent's session. `block-report` therefore reports `distinct_sessions: 1` for every handler. Its promotion rule needs at least 3 sessions, so it can never recommend promoting anything on a long-lived seat, and it flags all 11 promoted handlers as `promoted-but-cold`, even sed_blocker (60 blocks) and pipe_blocker (30).

2. **There is no agent ID**, so a first deny cannot be told apart from a repeat. The metric that matters is the **first-fire rate**: how many agents hit a rule at least once. CLAUDE.md guidance can only prevent a first fire; after it, the block message has already taught the rule. Raw counts overweight one agent that retries a pattern ten times.

3. **The two sources disagree.** block-report counts 132 secret_file_guard denies and the verdict log counts 65. They are not expected to agree, for two reasons:

   - **Window.** The verdict log is a capped rolling sample (`verdict_log.py`): when it fills, its oldest half is dropped. block-report reads every transcript still on disk.
   - **Attribution.** The verdict log records the rule ID the chain resolved for each decision. block-report reads the `BLOCKED [R-...]` headline out of the deny text, or a fingerprint for older text, and skips a deny it cannot attribute.

   For hot-list decisions, block-report is the source: it covers the longer window, and it now counts distinct agents per rule.

4. **One project is not a sample.** This repository is the daemon itself: it is heavy on secret-guard and worktree work and has unusual promoted config. A client seat will rank rules differently.

5. **No evidence that resident prose prevents denies.** sed_blocker is promoted, with about 1,000 tokens of prose, and still had 20 denies. Measuring this needs a before/after comparison on the first-fire rate.

### 2.4 Data to collect across projects

- Add `agent_id` (from the hook payload, or the transcript path for sub-agents) to every verdict record. Have `block-report` count **distinct agents per rule**.
- Add a `block-report --export` that writes only `{rule_id: {denies, agents, first_seen, last_seen}}` plus the daemon version. Rule IDs are public constants, so the export carries no project content.
- The owner collects exports from client seats (ballicom and others) by hand, merges them, and ships the result as the default hot list (section 7). Collection is never automatic and nothing is sent anywhere by the daemon.

## 3. Cost in tokens

### 3.1 Method and its limits

- **No Anthropic credential exists in this environment.** `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN` and `CLAUDE_CODE_OAUTH_TOKEN` are unset (checked with `[ -n "$VAR" ]`, never printed), and there is no `~/.claude/.credentials.json`. So the Messages API `count_tokens` endpoint could not be called.
- Every count below is from **tiktoken** `cl100k_base` and `o200k_base`. These are real BPE tokenizers, but **not Claude's**. cl100k is the tokenizer Plan 00116 used for its baseline (28,630 tokens), so the numbers compare with that history.
- **Treat every token figure as an estimate of Claude's count.** The ranking of the options should hold. The padding figure is the most tokenizer-sensitive, because it depends on how a tokenizer merges runs of spaces.
- **To get the real numbers:** run `measure_variants.py` (in this folder; it renders every variant to files), then send each file to `POST /v1/messages/count_tokens` with a credential. The text is public rule text from this repository.
- **Renders:** all variants come from the real `ClaudeMdInjector` on main (c8ff8f0b9), using every discovered library handler (210 handlers, 90 with rules, 157 rules) and nothing promoted. This is an upper bound for a client, which enables a subset.

### 3.2 The rule section alone, per option (157 rules)

| #   | Option                                                                              | Characters | cl100k |  o200k | vs (1) |
| --- | ----------------------------------------------------------------------------------- | ---------: | -----: | -----: | -----: |
| 1   | Current padded 4-column table                                                       |    118,136 | 11,833 | 11,893 |      - |
| 2   | Unpadded 4-column table (`compact_tables`)                                          |     43,847 | 10,685 | 10,737 |   -10% |
| 2w  | Unpadded table without the Why column                                               |     29,402 |  7,725 |  7,779 |   -35% |
| 3w  | One line per rule: `ID: blocked - why - fix`                                        |     43,007 | 10,474 | 10,523 |   -11% |
| 3   | **One line per rule: `ID: blocked - fix`**                                          |     28,574 |  7,518 |  7,569 |   -36% |
| 3f  | One line per rule: `ID: fix`                                                        |     17,298 |  4,730 |  4,763 |   -60% |
| 4   | **Skills-style: one line per handler, `name: description [IDs]`**, detail on demand |     12,281 |  3,566 |  3,608 |   -70% |
| 4n  | Skills-style without the rule IDs                                                   |      8,501 |  2,030 |  2,041 |   -83% |
| 5   | XML tag per rule: `<rule id="ID">blocked - fix</rule>`                              |     31,260 |  8,477 |  8,526 |   -28% |
| 5b  | XML section tags around option 3's lines (`<rules>...</rules>`)                     |     28,591 |  7,525 |  7,576 |   -36% |
| -   | Rule IDs only, space-separated                                                      |      3,599 |  1,421 |  1,452 |   -88% |

What the table shows:

- **Padding costs about 1,150 tokens (cl100k), 9.7% of the table.** It is 63% of the table's characters. Removing it is worth doing, because it is free and stops the diff churn when a cell changes width, but it is not the big win.
- **The Why column costs about 2,960 tokens (28% of the unpadded table).** Dropping it is the largest single saving that keeps one line per rule. Compare 2 with 2w, and 3w with 3.
- **Table structure itself is cheap.** An unpadded table without Why (2w) costs only about 200 tokens more than the same text as lines (3). So the bigger gain is not "table versus list" but "which fields stay resident".
- **XML tags: wrap sections, not rules.** A tag around each section costs about 7 tokens (5b against 3). A tag around each rule adds about 960 tokens (5 against 3), 13% more.
- **Skills-style is the cheapest option that keeps every rule ID resident** (3,566 tokens). The fix text moves to the block message and `explain-rule`.

### 3.3 Dropping Why, which the block message already carries

- The repeat-fire message `RuleFormatter.terse()` (core/rule.py:103-121) prints `BLOCKED [ID]: blocked — why. Fix: fix. Full detail: … explain-rule ID`, so Why is in it verbatim.
- The first-fire message `verbose()` (rule.py:142-154) prints the headline plus `Rule.verbose`, the teaching text, which explains the consequence in its own words.
- So keeping Why resident in CLAUDE.md duplicates text that the agent receives at the moment it matters. **Saving: about 2,960 tokens (cl100k) on the full library.**
- Fix is different. The first-fire message does **not** print `rule.fix` or the explain pointer (section 5), so Fix can only leave CLAUDE.md once section 5 is done.

### 3.4 Promoted prose is the other large cost

Full `get_claude_md()` prose per handler, in cl100k tokens:

| Handler           | Tokens | Handler             | Tokens |
| ----------------- | -----: | ------------------- | -----: |
| destructive_git   |  2,918 | auto_continue_stop  |  1,140 |
| pipe_blocker      |  1,914 | sed_blocker         |  1,019 |
| secret_file_guard |  1,787 | goal_injection      |    914 |
| lint_on_edit      |  1,660 | project_containment |    906 |
| plan_qa_edit      |  1,277 | sensitive_content   |    895 |

- All handlers' prose together comes to 59,917 tokens.
- This repository's 11 promoted handlers cost 8,503 tokens, more than its whole rule table.
- Promoting the 5 most-denied handlers in full would cost 5,938 tokens. So a **hot tier must not mean full prose**: it should mean the rule lines of the hot rules, plus at most a short summary.

## 4. History: did a terse tier or per-handler selection exist and get lost?

**No terse tier or selection setting ever existed. The block did use to list only some handlers, and that changed on purpose in v3.57.0.** Evidence is from `git log --all -S/-G` over src/, CLAUDE/, docs/ and .claude/, Plans 00116, 00134 and 00203, and CLAUDE/UPGRADES.

- **From v2.30.0 to v3.56.x, listing was selective.**
  - `get_claude_md()` became abstract in 4416f1eef (v2.30.0, 2026-04-02). At first only pipe_blocker and auto_continue_stop returned prose. The other 77-plus handlers returned `None` and did not appear in the block at all.
  - Coverage grew to 43 sections (with 52 `None`) by the v3.52 audit.
  - Plan 00203 (5225bad1, v3.53.0) formalised `None` as a reasoned opt-out, and that opt-out still exists.
  - **This is most likely the "only some handlers were documented" that the owner remembers.**
- **v3.57.0 (Plan 00116) made the block list everything, on purpose.**
  - ff31c7e34, 8ac07a05e, ba8860edc, 00259310d. truth-changes/v3.57.0.yaml:132-150 records the old behaviour as "every handler's FULL guidance" and the new as "complete COVERAGE (every rule still has a row) but summarised depth".
  - Every blocking rule became a table row; advisories became one-line bullets.
  - This was a deliberate change of contract, not a feature removed by accident. It did cancel the earlier selectivity. The release that ended "only some handlers listed" is **v3.57.0**.
- **No other selector ever existed.** `git log --all -S` finds nothing for `always_listed`, `claude_md_mode`, `summary_only`, `include_in_claude_md` or `claude_md_enabled`.
  - "terse" in the history always refers to the deny-time DisclosureTracker (first deny verbose, repeats terse), never to a CLAUDE.md tier.
  - The only later exclusions are dormant handlers (Plan 00390) and `guidance_relevant()` (912d9d539, Plan 00474, not yet tagged).
- **`promoted_handlers` has defaulted to `[]` since it was added** (8ac07a05e).
  - The 11-handler list exists only in this repository's `.claude/hooks-daemon.yaml` (fde572678).
  - The init template has never emitted a `promotion` key.
  - So no client ever had a promoted list to lose. Every client without a `claude_md` key has rendered every blocking rule as a table row since v3.57.0.
  - The earlier bloat report said this repository promotes 5 handlers. It promotes 11.

## 5. Keeping the rule-ID-to-fix mapping reachable from every block message

### 5.1 How block messages are produced today

| Path                                                                                         |  Shows the ID   |           Shows `rule.fix`           | Names `explain-rule` |
| -------------------------------------------------------------------------------------------- | :-------------: | :----------------------------------: | :------------------: |
| First fire, `RuleFormatter.verbose()` (rule.py:142-154, via core/disclosure_tracker.py:60)   |       yes       | only if the teaching text repeats it |          no          |
| Repeat fire, `RuleFormatter.terse()` (rule.py:103-121)                                       |       yes       |                 yes                  |         yes          |
| Hand-written reason wrapped by `_filed_under_rule` (core/result_types.py, `headline()` only) |       yes       |         handler's own words          |          no          |
| A deny attributed to a rule only by `chain.py:1070-1091` (first declared rule ID)            | in the log only |                  no                  |          no          |

For example, an `R-FLAGGABLE-CONTENT-CHANNEL` deny met while writing this document carried the ID, a clear remedy and a "To disable" line, but no `explain-rule` pointer.

Today, the safety net for a first fire is the CLAUDE.md row. Once a rule's Fix leaves CLAUDE.md, the block message has to carry it.

### 5.2 Proposal

- **One footer, appended in one place.** Every restrictive result that carries a `rule` ends with:
  `Fix: <rule.fix>  Detail: <wrapper> explain-rule <ID>`
  The footer is added only when the reason does not already contain that pointer. It goes in the chain, where a result's `rule` is resolved (`core/chain.py`, near :1070-1091), so every handler path is covered, including hand-written reasons, with no change to any handler.
- **The test:** for every rule in `explain-rule --list`, a deny produced through the acceptance playbook contains its ID and its `explain-rule` pointer. A parity test, like the existing `tests/unit/test_rule_parity.py`, fails when a new rule path lacks it.
- **On-demand detail stays in `explain-rule`.** It already resolves every rule ID, prints Blocked, Why, Fix and the teaching text, and follows the install mode's wrapper path.
  - A per-handler file is optional (owner decision Q7). For example, `.claude/hooks-daemon/rules/<ID>.md` written by `generate-docs`, which today writes `.claude/HOOKS-DAEMON.md`.
  - A file can be read with `Read` when the daemon is down; the CLI cannot. But a file is a second source that can drift.

## 6. Options and recommendation

The options below are for the whole block on the full library (intro, about 1,190 tokens, and advisories, about 1,140, included where the variant keeps them).

| Option | Description                                                                                                                                                   | Block tokens (cl100k) | Saving vs today |
| ------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------: | --------------: |
| 0      | Today: padded 4-column table                                                                                                                                  |                14,158 |               - |
| A      | Unpadded table (formatter `compact_tables`)                                                                                                                   |                13,010 |             -8% |
| B      | `ID: blocked -> fix` list (the parked quick branch)                                                                                                           |                10,158 |            -28% |
| C      | `ID: fix` list                                                                                                                                                |                 7,370 |            -48% |
| D      | Tiered: 5 hot handlers in full prose plus one line per other handler                                                                                          |                10,500 |            -26% |
| **R**  | **Tiered: hot rules as `ID: blocked - fix` lines, every other blocking handler skills-style, advisories as one line of names, XML section tags, short intro** |             **4,082** |        **-71%** |
| R-min  | R with no advisories line and IDs-only handler lines                                                                                                          |                 2,309 |            -84% |

**Recommendation: R**, after the section 5 footer ships, in this order:

1. **Hot tier (resident, per rule).** Rules whose first-fire rate across projects is above a threshold, capped by a token budget. Each is one `ID: blocked - fix` line. With today's data that is about 10 rules and, as an ESTIMATE, about 450 tokens. Why is not resident; prose is not resident unless promoted.
2. **Every other blocking handler, skills-style (resident, one line).** `handler_key: <first rule's blocked text> [R-ID R-ID]`. The agent sees what exists and which IDs belong to it. Fix comes from the block message, and detail from `explain-rule`.
3. **Advisories: one line of names** (about 220 tokens), pointing at `explain-handler`. Alternatively drop the line entirely (owner decision Q2). Advisories already arrive with their own guidance when they fire.
4. **Promoted prose remains an opt-in per project** (`promoted_handlers`), unchanged in meaning. Section 7 adds a size budget per prose section.
5. **Section wrappers as XML tags** (`<hot>`, `<rules>`, `<advisories>`) instead of markdown headings and tables. Every line is in a form mdformat leaves alone, so there is no padding, no pipe-splitting and no diff churn when a cell's width changes.

On the client's configuration, R is an ESTIMATE of about 11,700 down to about 4,000 tokens. On this repository it would be about 4,100 tokens plus whatever the owner keeps of the 8,503 tokens of promoted prose.

**Why not B or C alone?** They are smaller changes, but they still grow linearly with the rule count, at about 48 tokens per rule for B and about 30 for C. R grows by about 40 tokens per handler, and adds rule lines only for rules the data marks as hot.

**What R gives up.** For a cold rule the agent no longer sees the Fix before its first deny. Section 2 is the evidence that this is acceptable: 130 of 157 rules were not denied once in five days of heavy use. The deny message, with the footer, delivers Fix at the moment it is needed.

## 7. Declaring tiers

| Approach                                                        | For                                                                           | Against                                                                                                      |
| --------------------------------------------------------------- | ----------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------ |
| Handler-level attribute (`Rule.hot = True` or `CLAUDE_MD_TIER`) | Reviewed with the code; ships with the release                                | Frequency is a fact about usage, not about code; it rots silently                                            |
| Per-project config only (`promoted_handlers` style)             | Each project decides                                                          | Every client starts with nothing; nobody tunes it (the client has no `claude_md` key at all)                 |
| Local data, chosen automatically at restart                     | Adapts to the project                                                         | The block churns whenever counts shift; a new project has no data; it depends on a log that is not committed |
| **Shipped data plus project override (recommended)**            | Good default from real cross-project data; projects can adjust; deterministic | Needs the section 2.4 collection step at release time                                                        |

**Recommended mechanism:**

- A constants module, `constants/claude_md_hot_rules.py`, holds `HOT_RULE_IDS`. It is regenerated at release time from the merged exports, and a test checks that every ID exists. Until cross-project data exists, it is seeded from this repository's numbers in section 2.2. It is a list of rule IDs, not handler keys, so a 15-rule handler can contribute one hot line.

- The project override goes under `claude_md:`:

  ```yaml
  claude_md:
    hot_rules:
      add: [R-GIT-RESET-HARD]      # make resident
      remove: [R-SECRET-READ]      # demote to the handler line
    promotion:
      promoted_handlers: []        # unchanged meaning: full prose, opt-in
    max_block_tokens: 5000         # section 9
  ```

- **How `promoted` relates.** Promotion stays the prose tier, above hot. A promoted handler shows its prose plus its `IDs:` line and is not repeated in the hot or handler lines. `block-report`'s promote/demote advice is rewritten to advise on `hot_rules` (per rule, by distinct agents). It recommends prose promotion only when a rule keeps being denied by agents that already have its hot line, which is evidence that the one line is not enough.

- **Dormant and `guidance_relevant()` exclusions apply unchanged.**

## 8. Compatibility and migration

- **Default output changes for every client:** the table is replaced by tiered lines. Record it in `truth-changes` (superseding the v3.57.0 "every rule still has a row" wording), with a release note and a `config-changes` entry for `claude_md.hot_rules` and `claude_md.max_block_tokens`.
- **A temporary escape hatch:** `claude_md.rules_format: table | list | tiered`, defaulting to `tiered`. It keeps the old shape for one release cycle. The parked quick branch already implements `list`. `table` keeps the pipe-escaped table from PR #319.
- **No client config breaks.** `promoted_handlers` keeps its meaning; new keys are optional; unknown-key tolerance is unaffected.
- **The `markdown_table_formatter` PostToolUse handler needs no change.** The tiered block has no tables, so an agent's edit to CLAUDE.md cannot re-pad it.
- **This repository's 11 promoted handlers are kept as they are.** Pruning them is owner decision Q4. The data says 6 of them cost about 4,000 tokens for no denies.

## 9. Size gate

- **Measure tokens, not characters.**
  - Characters mislead badly on padded tables (about 10 characters per token) and are fair on lines (about 3.8).
  - The daemon should not take on a tokenizer dependency, so the gate uses a dependency-free estimate, calibrated against `count_tokens` once a credential is available.
  - With no tables in the block, the measured line forms run 3.4 to 4.0 characters per cl100k token, so characters ÷ 3.6 tracks cl100k within about 10%. That is the proposed estimator.
- **CI test:** render the full library with nothing promoted and fail above `DEFAULT_MAX_BLOCK_TOKENS` (proposed 5,000). This is what would have caught the drift after Plan 00116.
  - The parked branch's `max_block_chars: 45,000` is about 11,000 to 12,000 tokens. That suits option B, but is far too loose for R.
- **SessionStart advisory, never a deny:** when this project's rendered block exceeds `claude_md.max_block_tokens`, the advisory names the three largest contributors (usually promoted prose) and the config line that trims each.
- **Per-section budget:** an advisory at render time when a promoted handler's prose exceeds 800 tokens. destructive_git, pipe_blocker, secret_file_guard, lint_on_edit, plan_qa_edit and auto_continue_stop exceed it today.
- **docs-optimise / footprint:** `docs_qa/footprint.py` reports bytes. Add the token estimate beside them, so the `docs-optimise` skill ranks by the same unit.

## 10. Phased plan

### Phase 0: correctness (in flight)

- [ ] Pipe escaping in `RuleFormatter.table_row`, a 4-cell parity test, and removal of the self_matching_process_probe workaround (PR #319).

### Phase 1: the block message carries Fix and the pointer

- [ ] Append the `Fix: … Detail: … explain-rule <ID>` footer centrally for restrictive results that carry a rule, without duplicating it.
- [ ] Add a parity test: every rule's deny, through the acceptance playbook, carries its ID and pointer.
- [ ] Add the footer to `RuleFormatter.verbose()`'s output, so first fires match repeats.

### Phase 2: telemetry fit for the decision

- [ ] Add `agent_id` to verdict records. Count distinct agents per rule in `block-report`.
- [ ] Fix `distinct_sessions` for sub-agent transcripts. Reconcile block-report against the verdict log, or document why they differ.
- [ ] Add `block-report --export`: rule IDs and counts only, plus the daemon version.
- [ ] Add a `hooks-daemon` skill step for the owner to collect exports from client seats.

### Phase 3: renderer

- [ ] Add a tiered renderer: hot rule lines, handler lines, an advisories line, XML section tags and a short intro.
- [ ] Add `claude_md.rules_format` with `tiered` as the default and `list` and `table` kept for one cycle.
- [ ] Drop Why from every resident form.

### Phase 4: tier data

- [ ] Add `constants/claude_md_hot_rules.py`, seeded from section 2.2 and regenerated from exports at release.
- [ ] Add the `claude_md.hot_rules` add/remove override and validation (unknown IDs are a config error).
- [ ] Rewrite block-report's promote/demote advice around hot rules.

### Phase 5: size gate

- [ ] Add a token estimator and the CI budget test on the default render.
- [ ] Add a SessionStart advisory for `claude_md.max_block_tokens`, and the per-prose-section advisory.
- [ ] Add a token column to the footprint report.

### Phase 6: release

- [ ] Write the truth-change superseding v3.57.0's coverage wording, the config-changes entries and a release note.
- [ ] Regenerate this repository's block, and measure it with `count_tokens` if a credential is available.

## 11. Decisions for the owner

1. **Can the Fix for a cold rule live only in the block message** (option R, about 4,100 tokens)? Or must every rule's Fix stay resident (option C, `ID: fix`, about 7,400 tokens)?
2. **The advisories line:** keep it (about 220 tokens) or drop it?
3. **The source of the hot list:** shipped from cross-project data (recommended), automatic from each project's local log, or manual per project?
4. **This repository's 11 promoted handlers** (8,503 tokens): keep them, or prune to those the data supports?
5. **Collecting telemetry from client seats:** which seats, and is a rule-ID-plus-count export acceptable to share?
6. **The block budget:** 5,000 estimated tokens for the default render, or a different number?
7. **Detail on demand:** `explain-rule` only, or also a generated per-handler or per-rule file?
8. **The parked quick branch** (`list` default plus a 45,000-character gate): ship it now as an interim step (-28% on the client), or wait for R?

## Appendix: reproducing the numbers

- `measure_variants.py` in this folder renders every variant with the real injector and counts tokens with tiktoken. Run it from the repository root with `PYTHONPATH=src:<dir with tiktoken>` and an output directory as its argument.
- Verdict figures come from `jq` over `untracked/logs/hooks/verdicts.jsonl`, selecting `verdict=="deny"` and `synthetic==null`, grouped by handler and rule.
