# Roadmap review: fact-check and acceptance criteria (Plan 00658 PLAN.md)

Checked against the current tree and `gh issue view 457 --json title,state,body,comments`.

## REFUTED / not verifiable (most consequential first)

1. **Plan 00656 "Task 2.11" does not exist.** `CLAUDE/Plan/00656-branch-hygiene-merged-is-handover/PLAN.md` lists Tasks 2.1 to 2.9
   only (grep for `2.10` and `2.11` finds nothing). The roadmap cites "Plan 00656 Task 2.11" in Phase 1 and in Related.
   Fix: cite the commit `992e4023f` ("scratch sweep asks git once per run") or the real task id.
2. **The scratch-sweep timings (64.3 s, 24.4 s, 15.7 s) appear nowhere in the repository** (grep of CLAUDE/Plan/00656\*: no hits; the
   only hits for them are in 00658 PLAN.md itself). Commit 992e4023f confirms the mechanism (shared scan cache, sub-roots derived
   from the parent's grep), so "algorithmic fix, git asked once per run" is VERIFIED, but the three numbers are
   UNVERIFIABLE-HERE. Record them in a 00656 journal entry or cite where they came from.
3. **"The owner's rule 'Rust where it pays, with an honest roadmap'" has no source.** The phrase occurs only in
   Performance/README.md line 32 and the 00658 journal, both written by this work. It is not in the owner's quoted words (Q16 says
   "establish a clear roadmap" and "be honest about it"). Mark it as the coordinator's wording, or quote the owner.
4. **Owner quotes at 15:45Z, 15:46Z, 15:28Z, 15:28:58Z and the short Q16 form are UNVERIFIABLE-HERE.** No file in the repo carries
   them (grep for "remove python", "something very", "sub optimal", "fast daemon": no hits in 00658 or 00659). The long Q16 passage
   matches 00659 PLAN.md lines 21 to 25. The Q15 text is relayed (not checked against teamchat).

## Claim table (condensed)

| Claim                                                                                                                                          | Verdict                                 | Evidence                                                                                                                     |
| ---------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------- |
| Forwarder 14.5/15.9/8.1, relay 6.8/7.1/1.2, floor 2.8/3.0/2.3 ms                                                                               | VERIFIED                                | evidence/forwarder.json, 50 rounds                                                                                           |
| 7.7 ms wall, 6.9 ms CPU per hook (14.5-6.8; 8.1-1.2); about 15/14 per tool call                                                                | VERIFIED                                | arithmetic on the JSON; MEASUREMENTS §4                                                                                      |
| Read 3.4, Edit 7.2, Bash 10.7, 16 KB Write 120.1 ms; 103.0 ms for block-secret-file-read                                                       | VERIFIED                                | MEASUREMENTS §1                                                                                                              |
| 90 PreToolUse handlers about 9 ms; 825 KiB alloc; others under 40 KiB                                                                          | VERIFIED                                | §2                                                                                                                           |
| Peak RSS under 500 KiB; 17,000 / 101,176 KiB; 179,224 / 203,448 KiB after 5h36m; "about 84 MB"                                                 | VERIFIED                                | §3 (101,176-17,000 = 84,176)                                                                                                 |
| Disk I/O negligible, one writer of 860 bytes; no subprocesses on seven payloads                                                                | VERIFIED                                | §2                                                                                                                           |
| Load average 6 to 9; §5 run invalid                                                                                                            | VERIFIED                                | header and §5                                                                                                                |
| Missing-numbers list                                                                                                                           | VERIFIED                                | "Not done yet" items 1 to 4 plus #457 comment 4 (lifecycle chains)                                                           |
| "Brief gave 10 to 12 ms"                                                                                                                       | VERIFIED                                | Plan 00652 H3 row ("10 to 12 ms floor per event")                                                                            |
| Already Plan 00652 Task 2.3 (H3); H2 / N467 content scan                                                                                       | VERIFIED                                | 00652 PLAN.md lines 48, 49, 115, 119                                                                                         |
| Rule 1 quote                                                                                                                                   | VERIFIED                                | Performance/README.md lines 30-31 (line wrapped in the file; text identical). The file now also carries a "Superseded" note. |
| #457 title, OPEN, 2026-12-07 Rule 1 wording, 1.9 s start-up, dispatch-budget chains, PyO3/maturin, wheels from native-builds CI, parity corpus | VERIFIED                                | gh output; release-assets.yml mentions native-builds job                                                                     |
| Plan 00154 ruled against a full rewrite                                                                                                        | VERIFIED                                | Performance/README.md line 60 "No Rust rewrite is justified"                                                                 |
| `relay/hooks_relay.rs`                                                                                                                         | VERIFIED                                | `relay/` holds hooks_relay.rs, build.sh                                                                                      |
| 00659 at Completed/00659-evidence-based-rust-roadmap/ with MEASUREMENTS.md, evidence/                                                          | VERIFIED                                | ls                                                                                                                           |
| Plans 00630, 00497, 00515, 00487, 00468, 00652 paths                                                                                           | VERIFIED                                | directories exist                                                                                                            |
| DESIGN.md §11, §13, §14, §15                                                                                                                   | VERIFIED                                | headings at lines 380, 429, 469, 514                                                                                         |
| "00659 verdict task required plugins reach Rust only through plugin_api"                                                                       | VERIFIED                                | 00659 PLAN.md line 98                                                                                                        |
| #586 signed-tag verifier                                                                                                                       | NOT CHECKED (not in scope of this pass) |                                                                                                                              |

## Acceptance criteria

- (a) **MET, with caveat.** Quotes are at the top and the two coordinator summaries (15:45Z, 15:25Z) are marked "Summary". Verbatim
  accuracy of the unlisted quotes is unverifiable here (item 4). Entries are not in time order (15:28Z after 15:46Z); harmless.
- (b) **MET.** The Vision section covers a Rust core from the relay, plugins as the unit, Python offload, and why. The "why" for plugins
  (idle memory is set by imports) sits in Phase 2, not in Vision. Consider one sentence in Vision.
- (c) **MET, with caveats.** Every phase has exit criteria; no time estimates (the "5h36m" is a measurement). Phase 1 lists
  recorded versus missing numbers for all four areas. The scratch example is present but see refuted items 1 and 2.
- (d) **MET.** Task 1.1 is the double-hop with the recorded numbers and the discrepancy against the brief.
- (e) **MET.** Open decisions list options A/B/C and the trust questions, with the coordinator's first-party-only recommendation, and
  settle nothing. Task 2.1 and 2.5 are unchecked.
- (f) **MET.** Each of Phases 1 to 5 has a "Does NOT do" line.
- (g) **MET on #457 link and Rule 1 superseded; attribution is weak.** #457 is in the header and Related. The superseding phrase is
  attributed to "the owner" (see item 3).

## Over-engineering and shippability flags

1. **Phase 1 is not shippable alone.** Its exit requires "the forwarder hop is gone", but the fix ships in Plan 00652 Task 2.3. Either
   split it out of the exit or state the dependency.
2. **Phase 2 commits to a Rust seam before measurement.** Task 2.6 adds a reserved entry point for Rust pure functions, and Phase 3
   Task 3.2 then calls through `plugin_api`. Phase 3 therefore depends on Phase 2.6, which contradicts "may run alongside Phase 2" and
   "each phase ships alone". Phase 3 should expose a plain Python wrapper first and join `plugin_api` later.
3. **Phase 2 exit depends on Phase 1 budgets** that do not exist yet (Task 1.7), and the idle-memory case for plugins ("loading
   less") is an argument, not a measurement. It is a reasonable bet, but it is a design commitment ahead of the numbers. Consider a
   cheap measurement of "idle memory with the teamchat handlers not loaded" before Tasks 2.6 to 2.11.
4. **Phase 5 commits to a Rust build target in the plugin manifest and to "Python leaves the core"** as an end state before any
   Phase 3 or 4 result exists. The exit criterion (no interpreter for a no-Python project) is a design target. It is hedged by "where
   numbers show it pays", but the headline outpaces the evidence; mark Phases 4 and 5 as provisional.
5. Phase 4 correctly defers its design to its own plan (Task 4.1). No issue.
