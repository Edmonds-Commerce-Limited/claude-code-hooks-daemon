# Plan 00659: evidence-based Rust roadmap

**Status**: Superseded
**Created**: 2026-12-11
**Owner**: dev
**Priority**: Medium
**GitHub Issue**: #457
**Recommended Executor**: Opus
**Execution Strategy**: Single-Threaded

**Superseded**: folded into Plan 00658, the architecture roadmap
([PLAN.md](../../00658-plugin-system-design/PLAN.md)), on the coordinator's instruction. Its unfinished tasks continue there
as Phase 1 (measure) and Phases 3 to 5 (Rust). [MEASUREMENTS.md](MEASUREMENTS.md) and [evidence/](evidence/) stay in
this folder, and the roadmap links to them here.

It was parked by the coordinator on 2026-12-11 at 15:43Z, after the owner's Q18 put Plan 00649 first. Phase 1 was part
done; "Where it stopped" in [MEASUREMENTS.md](MEASUREMENTS.md) lists what was left.

## Overview

Job W9, moved from the release seat. The owner's ruling (Q16, 2026-12-11 15:33Z), verbatim:

> fast rust pure functions - stateless, pythong handlers can have a way to offload to rust within their own tool calls
> if it can make a serious difference somehow… we need to avoid fallling into an overengineering trap, and if the
> answer is really that the project is now big enough and heavy enough that it makes sense just to go to rust then we
> can do that - not all at once, but if that is where we need to go then we should be honest about it and establish a
> clear roadmap

This ruling supersedes Rule 1 of `CLAUDE/Performance/README.md` ("never compile policy"). It also supersedes the
narrower 2026-12-07 revision recorded on #457 ("handler decisions stay in Python; pure, side-effect-free primitives
may be Rust when measurements show a budget broken"). Updating the README is Task 3.2.

The deliverable:

1. Measure CPU, memory (idle, and peak per call) and disk I/O, per tool call and per handler.
2. Give an honest verdict: Python plus Rust helpers, or a staged move to Rust.
3. Lay out stages, each measured and each showing its win before the next starts. Stage 1 drops the bash forwarder in
   front of the Rust relay (`relay/hooks_relay.rs`).

It must fit the plugin design of Plan 00658 (branch `plan/plugin-system-design`).

**Related:**

- Plan 00652 (hot-path performance, In Progress) has the latency layer breakdown and the open hot spots. Stage 1 is
  its Task 2.3 (H3), and the content-scan cost below is its H2. This plan does not duplicate them; it links to them.
- The dedupe check
  ([report](subagent-reports/261211-hooks-daemon-plan-dedupe-scout.md)) found no live plan proposing a move to Rust.
  The completed decisions to respect are 00154 (no full rewrite), 00290 (the relay and its fallback ladder), 00554 (the
  Rust transport is the default), 00577 (the forwarder generator) and 00609 (byte-identical wrappers).

**What the partial measurements already say** ([MEASUREMENTS.md](MEASUREMENTS.md)):

- **Most calls are already cheap in the daemon.** Request CPU is 3.4 ms for a Read, 7.2 ms for an Edit and 10.7 ms for
  a Bash call.
- **The bash forwarder is the biggest fixed cost per call:** about 15 ms wall and 14 ms CPU per tool call.
- **One handler dominates what scales with content.** `block-secret-file-read` takes 103 ms of a 16 KB Write's 120 ms,
  and allocates 825 KiB.
- **No standard payload spawned a subprocess, and disk I/O per call is negligible.**
- **Memory is set at start:** about 84 MB of imports and handler build. A call adds under 0.5 MB. The live daemon grew
  about 78 MB over 5.5 hours, cause not yet known.

**Early reading, not yet the verdict:** this looks like a "Python plus targeted fixes" project, not a Rust rewrite.
The forwarder bypass and the content scan are where the time goes; the first is wiring and the second a pure function.
The missing measurements (the subprocess-spawning handlers, live per-call cost, and memory growth) could change that.

## Goals

- Measurements of CPU, memory and disk I/O per tool call and per handler, reproducible from scripts.
- An honest verdict, argued from those numbers.
- A staged roadmap: each stage with its measured win and a gate before the next. Stage 1 is the forwarder bypass.

## Non-Goals

- No Rust is written in this plan. Each stage becomes its own plan, or a task in Plan 00652.
- No change to handler policy.

## Tasks

### Phase 1: Measure

- [x] ✅ **Task 1.1**: Dedupe check and a survey of the existing measurement tooling.
- [x] ✅ **Task 1.2**: Uninstrumented request CPU per payload (MEASUREMENTS.md §1).
- [x] ✅ **Task 1.3**: Per-handler CPU, subprocesses, disk I/O and peak allocation (§2).
- [x] ✅ **Task 1.4**: Start and idle memory (§3), and the forwarder cost (§4).
- [ ] ⬜ **Task 1.5**: A valid live per-call run, replacing the invalid one in §5.
- [ ] ⬜ **Task 1.6**: The handlers that spawn subprocesses (git-touching Bash, `teamchat whoami` on a cache miss, `gh`,
  lint and eslint on Write): their child CPU when they fire, and how often they fire in a real session.
- [ ] ⬜ **Task 1.7**: The live daemon's memory growth over a working day. Tell caches from a leak with `tracemalloc`
  snapshots.
- [ ] ⬜ **Task 1.8**: Start-up CPU and import breakdown on a quiet host.
- [ ] ⬜ **Task 1.9**: Commit the benchmark scripts as `scripts/perf/` tools, with tests, and link them from
  `CLAUDE/Performance/README.md`. Today they are evidence copies in [evidence/](evidence/).

### Phase 2: Verdict

- [ ] ⬜ **Task 2.1**: The verdict, Python plus Rust helpers or a staged move, argued from Phase 1 and Rule 3's cost
  side: the binary matrix, the supply chain and a second toolchain. Include the fit with Plan 00658: a plugin calls
  Rust helpers only through `plugin_api`.

### Phase 3: Roadmap

- [ ] ⬜ **Task 3.1**: The staged roadmap. Each stage has its target, its measured win and its gate. Stage 1 is the
  forwarder bypass (Plan 00652 Task 2.3).
- [ ] ⬜ **Task 3.2**: Replace Rule 1 in `CLAUDE/Performance/README.md` with the owner's Q16 ruling.

## Success Criteria

- [ ] Every number in the verdict comes from a committed, re-runnable script.
- [ ] The verdict states plainly whether a move to Rust is warranted.
- [ ] Every stage of the roadmap has a measured gate before the next starts.
- [ ] Changes visible to clients go to the pending-release holding area
  (`CLAUDE/UPGRADES/UNRELEASED/`). This plan itself changes no config.

## Delivery & Milestones

- Partial measurements, parked: this branch, `plan/rust-roadmap`.
