Checked 81 live plans. Caller stated about 82. I count 81 folders with a `PLAN.md`, and every one has a non-terminal status, but my root listing was truncated at 100 of 3931 entries, so I cannot rule out an 82nd folder without a `PLAN.md`.

**Plan 00658 is not on disk.** It is absent from the live root and from `Completed/`, and a grep for "00658" or "plugin design" found no plan folder. I cannot verify that the roadmap fits its plugin design. Please confirm where 00658 lives (another branch, or not yet filed).

## Candidates

Plan 00652 — hot-path performance (In Progress)
  Overlap: both target hook-chain latency. Its Task 2.3 (H3) asks whether pointing the hook at the relay directly, with the bash forwarder kept as `--fallback`, removes the forwarder floor. That is the roadmap's stage 1. 00652 also lists a Rust rewrite or Rust helper as a Non-Goal, citing 00495 and 00529, so the roadmap contradicts its scope and must cite the owner ruling of 2026-12-11 to supersede it.
  Relationship: same deliverable

Recommendation: **merge into the existing plan** for stage 1. Make the new roadmap link 00652 and absorb Task 2.3 rather than duplicating it. The roadmap as a whole is not covered by any live plan, so it should still be filed. I did not find a live plan that proposes a Rust move. The other "Rust" hits in live plans were the word "trust".

Adjacent, not duplicates (not reported as candidates):
- 00650 (Blocked): Task 4.2 fault-injects a forwarder crash or timeout for Code Mode. Stage 1 changes the forwarder failure path, so this constrains stage 1.
- 00638 (Not Started): relay binary deployment and missing-binary surface. Overlaps with distribution of any compiled helper.

## Prior art (completed plans)

Grepped 548 archived plans. The term grep returned 60 hits, capped at the head limit, so the list below is the decision-bearing subset I opened.

- Plan 00154 (Complete) — Built: research on the all-Python daemon. Verdict: full Rust rewrite never (at most 4% end to end, costs auditability). Only a policy-free transport forwarder is worth compiling. Records about 85 ms per tool call and about 51 MB RSS.
- Plan 00155 and 00156 (Complete) — Built: per-Bash git fork cached, `jq` dropped, `init.sh` slimmed.
- Plan 00290 (Complete) — Built: `relay/hooks_relay.rs`, std-only and static musl, per-event Unix sockets. Owner ruling: opt-in, with a fallback ladder of relay, then `nc -U`, then bash plus python3. Stage 1 must keep that ladder.
- Plan 00294 (Complete) — Built: safe toggle and re-enable for the relay transport.
- Plan 00495 (Complete) — Built: start-up work and `RUST-HELPERS-ASSESSMENT.md`. Six candidate paths, none passes the cost test. The recommendation is no new native helper, and the one justified helper is the relay.
- Plan 00529 (Complete) — Built: the owner decision plan on the 00495 assessment. It records "relay stays opt-in". This is superseded on that point by 00554.
- Plan 00554 (Complete) — Built: makes the Rust transport the default, with legacy as opt-in. This conflicts with 00529's opt-in framing. 00554 is the later record, so cite it.
- Plan 00577 (Complete) — Built: forwarder stubs shellcheck-clean. Touches `forwarder_generator.py`, which stage 1 would change.
- Plan 00608 (Complete) — Built: provisioning builds the relay in the foreground. It warns and never aborts.
- Plan 00609 (Complete) — Built: tracked hook wrappers are byte-identical across machines. Stage 1 changes these wrappers, so it must preserve that property.
- Plan 00350 (Complete) — Built: CI builds the relay binary so transport gates run. Prior art for measurement gating.

Measurements the new plan must respect:
- 00652 Phase 0 (p50, host load 29 to 45, so compare rows only): whole Bash pre hook 168 ms; forwarder floor 10 to 13 ms per event; daemon over socket 162 ms; in-process 86 ms; Python transport fallback 340 to 480 ms per hook.
- 00652 H1 (config reload in scratch roots, about 135 ms per Bash call) dominates the Bash path. Task 2.1 is done, so any Rust verdict must be re-measured after it.
- Relay 4.3 ms p50 against 34.1 ms for the Python transport (from 00495 and the Performance README).
- Idle RSS about 51 MB (00154). I found no per-call peak RSS or disk I/O measurement in the plans I opened, so those are gaps the roadmap must fill.

Conflicts to resolve in the new plan:
- `CLAUDE/Performance/README.md` Rule 1 is still in force on disk, and the 2026-12-11 owner ruling is not recorded in anything I read. Rule 2 (compile only policy-free layers, on evidence) still stands. The README row at line 72 is stale, as 00495's fact-check noted.
- 00529's "relay stays opt-in" is superseded by 00554.

Coverage note: I read the status line of all 81 live plans. I read overviews only for 00652 and the completed plans named above, not for every live plan. I did not check GitHub issue #457.