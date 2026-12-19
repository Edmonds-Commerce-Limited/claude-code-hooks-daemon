## 19:21 · decision · — — Roadmap fact-check answered

The roadmap fact-check (subagent-reports/261211-roadmap-review-fact-checker.md) found criteria (a) to (g) met.

- **Two "refuted" claims:** Plan 00656 Task 2.11 and the sweep timings were flagged only because they live on `plan-00656-wrapup`, which is not yet on main. The roadmap now says where they are.
- **Owner quotes:** their source is named, since it is not in this repository: the teamchat questions room (Q15, Q16), relayed through the coordinator's brief.
- **"Rust where it pays, with an honest roadmap":** marked as the coordinator's summary, not an owner quote. The same change is made in Performance/README.md.
- **Over-engineering fixes:**
  - Phase 3 may run alongside Phase 2 only for built-in callers; the `plugin_api` route waits for Task 2.6.
  - The Phase 2 offload seam is room only, shaped when Phase 3 has a measured function.
  - Phase 5's Rust build target is decided only after Phase 4 beats the baseline.
- **Phase 1's dependency on Plan 00652 is kept on purpose:** the double-hop fix already lives there.
