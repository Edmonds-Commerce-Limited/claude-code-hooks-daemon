# Plan 00474: niggles ledger seventeen

**Status**: Blocked
**Created**: 2026-09-30
**Owner**: dev
**Priority**: Medium
**Recommended Executor**: Sonnet
**Execution Strategy**: Direct
**GitHub Issue**: #59 (the mkplan.bash worktree lock, fixed in this ledger and released in v3.68.0; closed 2026-10-11)

## Overview

The rolling ledger for defects found in passing. Ledger sixteen
([00466](../Completed/00466-niggles-ledger-sixteen/PLAN.md)) stays open for its own
entries, whose remaining branches the owner parked. But its PLAN.md reached
the 35,000-byte hard limit with N261, so its index table cannot take another
row. New entries are filed here, and 00466 takes no more.

Numbering continues from 00466, so an entry number stays unique across both
ledgers.

Each entry gets enough evidence for someone else to reproduce it, and ends
in a terminal state: fixed, graduated to its own plan, or dismissed as
not-a-defect with the reasoning kept.

## Goals

- Record each niggle with reproducible evidence in [NIGGLES.md](NIGGLES.md).
- Resolve each entry to a terminal state.

## Non-Goals

- Becoming a feature plan. A niggle that needs design graduates to its own
  numbered plan and leaves a pointer here.

## Niggles

What stands between `main` and the next release is in [RELEASE-BURNDOWN-3-70.md](RELEASE-BURNDOWN-3-70.md).

Full write-ups are in [NIGGLES.md](NIGGLES.md). The one-line-per-niggle status
table (252 rows) is in [STATUS-INDEX.md](STATUS-INDEX.md).
Counted by the status column's emoji:

- 62 rows are open (⬜): N943, `release-slate-check` counting stale In Progress plans; N942, pingbus not installed; N941, session-actions printing `scratch_sweep` with no reason or fix; N940, the `test_chain` budget-after-deny flake; N939, `ContractStalenessHandler()` built only to reach the version reader; N938, teamchat having no `post` verb; N937, pytest hanging at exit; N936, the `secret_file_guard` scan deadline denying harmless commands under load; N935, `examples/basic_setup/hooks-daemon.yaml` with handler options outside `options:`; N934, `markdown_organization` still offering `./untracked/` for ad-hoc docs; N933, no consume-then-remove deny for scratch body files; N932, `subagent_report_persistence` guidance not calling its store a crash net; N931, the report-path verifier not checking a plan-folder file named in the dispatch; N930, `dispatch_declaration` accepting the gitignored fallback (N930-N934 carried from superseded Plan 00560); N929, the teamchat role probe not proved from inside the daemon (from Plan 00631); N928, the unit CI leg being the slowest job; N927, `destructive_git` reading quoted `gh` comment prose as a command; N926, `staged_lint_gate` not running black; N925, provision's sync state file absent while a sync runs; N924, the emptied-UNRELEASED batch test blaming UNRELEASED for any failure; N529, the dispatch-declaration advisory not recognising a plan folder under `Completed/`;
  N528, targeted QA never running the under-3.10 `daemon/paths.py` import guard for an import-chain change; N526, the isolated perf-sweep CI job failing on a linear but slow full-QA script scan, with a large script's verdict unverified; N522, the Stop guidance claiming an awaiting-human stop drops every declared job's tick; N521, the supervisor's `HumanInputLine` carrying a lone Esc into the next read; N518 to N520, full-gate failures from issue #124's integration run that neither branch caused; N513 to N515, `docs-qa --footprint` edge cases from the Plan 00532 re-review; N512, a Rust typo with no near neighbour still excused; N510 and N511, the v3.70.0 Step 8 gate's false failures from tree activity during the run; N504 to N509, the v3.70.0 third delta review's edge cases; N499, `git -c k=v -C` passing `write_protected_paths`; N488 to N492, the v3.70.0 review's second-pass follow-ups; N479 to N483, the five Claude Code 2.1.293-2.1.302 changelog rows found by the v3.70.0 review; N467, the secret-file-read guard still scanning a large Write at about 1.7 ms per KB; N461, `plan_number_helper` denying a read of one existing plan as a next-number scan; N454, the protected-path guard denying a read-only grep loop; N455, CI-load failures (a Swift lint timeout scored as an allow, a timing bound); N424, the LSP guard denying a grep over piped output; N427, the provision sync tests leaving stub daemon processes behind; N430, the conflict-marker gate denying a commit into a repository the same command creates; N435, the report-path verifier resolving a worktree agent's relative path against the main checkout; N443, upstream's `agent_id` now also identifying in-process teammates; N447, the conflict-marker gate grepping excluded paths before filtering (#99); and N451, a stop-hook prose pattern arming the human-blocked marker on a plural. N53 of archived ledger 00466 is 🟡: batch AJ reproduced
  the mechanism of an exit 127 and extended the diagnostic, but the live cause awaits a recurrence. The other 41 of the
  "42 still open in 00466" were fixed on main (39), fixed by batch AI (N33) or graduated to Plan 00485 (N96); see
  [the 00466 evidence](../Completed/00466-niggles-ledger-sixteen/STATUS-2026-10.md).
- No row awaits an owner decision. The owner ruled on all 15 questions in
  [OWNER-QUESTIONS-261011.md](OWNER-QUESTIONS-261011.md) on 2026-10-11, recorded in
  [OWNER-RULINGS-261011.md](OWNER-RULINGS-261011.md):
  - 2 rows are closed by the ruling (N333, N397);
  - 12 of the 15 went into progress: batches AL, AM and AN, the supervisor items, or a GitHub issue (rows since fixed are counted below);
  - 1 stays part-fixed (🟡, N376), with its remainder tracked in #107, folded into Plan 00476 (Design 6);
  - the new work the owner asked for is filed as GitHub Issues #106 to #110. #104, the usage-aware sub-agent cutoff, came from a separate owner request the same day, not from this sheet.
- 170 rows carry ✅ (166 of the 221 N rows, plus 4 "carried from dropped branch" summary rows) (fixed, dismissed, remedied, guarded or closed); 6 of them also carry a 🚫 limit, and
  2 also carry 🔄: N280 (guarded by batch AN) for its review follow-ups, and N425 (fixed) until CI confirms
  it. N428 (the Python 3.11 CI hang) is confirmed by main run 38204671323.
- 7 rows record a deliberate limit (🚫); 19 are in progress or graduated (15 🔄, 3 🟡, 1 ↩️), N280, N425 (main CI red after batch AL), N431 (the CI fallback's daemon idles out) and N433 (a quiet journal
  fails CI) among the 15.

## Tasks

### Phase 1: Work the ledger

- [ ] 🔄 **Task 1.1**: Bring every entry above to a terminal state.

## Success Criteria

- [ ] Every entry is fixed, graduated with a pointer, or dismissed with the
  reasoning recorded.
- [ ] Every release-bound consequence is in the pending-release holding area,
  or the entry says it has none.

## Delivery & Milestones

- Opened when ledger sixteen (00466) reached its PLAN.md size limit.
