# Plan 00658: Architecture roadmap: plugins and a Rust core

**Status**: In Progress
**Created**: 2026-12-11
**Owner**: dev
**Priority**: Medium
**GitHub Issue**: #457
**Recommended Executor**: Opus
**Execution Strategy**: Single-Threaded

## Owner direction (2026-12-11)

The owner's words, quoted verbatim as relayed by the team coordinator, spelling included. Where only the coordinator's
summary reached this plan, it is marked as a summary and not quoted. The source is the team's teamchat questions room
(Q15, Q16) and the coordinator's brief of 2026-12-11 19:11Z; none of it is stored in this repository.

- **15:45Z.** Summary: plugins allow breaking up the monolith; they are phase 2; bundle them with the Rust conversion.
  Verbatim: "remove python from core and release rust plugins".

- **15:46Z.** "ensure this is documented - i think we're starting to move towards somethign very powerful"

- **15:28Z.** "I dont just want to look for sub optimal python coding practices, I want to enable more raw performance
  and lower memory footprint"

- **15:28:58Z.** "it might be the relay itself becomes the foundation of the fast daemon"

- **15:33Z** (Q16). "deynying rust for "complex stateful handlers" might shoot us in the foot… fast rust pure functions -
  stateless, pythong handlers can have a way to offload to rust… avoid fallling into an overengineering trap… establish
  a clear roadmap". The longer passage recorded in Plan 00659:

  > fast rust pure functions - stateless, pythong handlers can have a way to offload to rust within their own tool
  > calls if it can make a serious difference somehow… we need to avoid fallling into an overengineering trap, and if
  > the answer is really that the project is now big enough and heavy enough that it makes sense just to go to rust
  > then we can do that - not all at once, but if that is where we need to go then we should be honest about it and
  > establish a clear roadmap

- **15:24Z** (Q15, plugins). Its own repo, versioned, a formal upgrade; min version required and max tested advisory,
  never blocking daemon upgrades; track a branch or a tag; a vendor `plugins/` dir cloned to the latest tag. The full
  text:

  > so the idea here would be a bit like hooks daemon itself - the repo is third party, versioned, pulled and upgraded
  > via a formal process never ad hoc, with an upgrade system. We would need to confirm that plugins have a hooks
  > daemon version compatibility, I'd suggest min version is required, max tested version which shows where it was
  > tested and shown ok but it does not block hooks daemon being upgrade - you just know what if you go beyond max
  > tested AND you find bugs then chances are its because the plugin needs a fix -never block hooks daemon upgrades
  > though
  >
  > plugins subscription should be very muh like php composer - model on this, but no need for too much gfancy
  > features, sohuld be able to track a custom branch or a tag though - but a vendor /plugins/ dir within hooks daemon
  > install where the plguin repos get cloned normaly to the latest tag
  >
  > these are just ideas - think it all through, look for prior art etc, think about security

- **15:25Z.** Summary: the owner is worried about memory at idle and per call, and about disk I/O.

## Vision

The daemon grows a Rust core out of the Rust relay it already has (`relay/hooks_relay.rs`). Plugins become the unit of
extension: a versioned repository a project subscribes to, pinned by a lock. Python handlers keep their decisions
readable and offload hot, stateless pure functions to Rust where a measurement shows it pays. Over time Python leaves
the core: the built-in handlers move into first-party plugins, and a plugin can ship as Rust. The aim is more raw speed
and a smaller memory footprint, in steps that each prove their win on numbers before the next one starts. This is not
a rewrite: every phase leaves a working daemon behind it.

**The rule this replaces.** `CLAUDE/Performance/README.md` Rule 1 reads: "**Rule 1 — never compile policy.**
Handlers/strategies stay readable Python, unconditionally. Client-side introspectability is the product." The owner
narrowed it on 2026-12-07 (GitHub #457): "Handler decisions stay in Python. Pure, side-effect-free primitives may be Rust
when measurements show a budget broken." Both are superseded by the owner's rule, in the coordinator's words **"Rust where
it pays, with an honest roadmap"** (a summary of the 15:28Z and 15:33Z messages above, not a quote), and this plan is that
roadmap.

## Phases

Each phase ships on its own and names what it does NOT do. A phase starts only when the one before has met its exit
criteria, except where a phase says otherwise.

### Phase 1: Measure first

Record idle memory, per-call memory, per-call latency and disk I/O before anything is rewritten. The numbers and their
scripts come from Plan 00659, now folded in here:
[MEASUREMENTS.md](../Completed/00659-evidence-based-rust-roadmap/MEASUREMENTS.md) and
[evidence/](../Completed/00659-evidence-based-rust-roadmap/evidence/).

**Numbers that exist** (taken under a host load average of 6 to 9; compare rows, not absolutes):

- **Per-call latency:** request CPU p50 is 3.4 ms for a Read, 7.2 ms for an Edit, 10.7 ms for a Bash call and 120.1 ms
  for a 16 KB Write (MEASUREMENTS.md §1).
- **Per handler:** `block-secret-file-read` takes 103.0 ms of the 16 KB Write. On a Bash call the 90 PreToolUse
  handlers sum to about 9 ms (§2).
- **Per-call memory:** peak RSS above the pre-call RSS is under 500 KiB. `block-secret-file-read` allocates 825 KiB on
  a 16 KB Write; every other handler stays under 40 KiB (§2, §3).
- **Idle memory:** 17,000 KiB for the interpreter alone and 101,176 KiB after the controller is built. The live daemon
  reached 179,224 KiB RSS (203,448 KiB VmHWM) after 5h36m of serving a session (§3).
- **Disk I/O per call:** negligible. No handler read from disk, and only one wrote (860 bytes) (§2).
- **Subprocesses:** none spawned on the seven standard payloads (§2).
- **The forwarder hop:** see Task 1.1.

**Numbers still missing** (MEASUREMENTS.md "Where it stopped"):

- a valid live per-call run: the §5 run is invalid and must not be used;
- why the live daemon grows, caches or a leak;
- the handlers that spawn subprocesses (git-touching Bash, `teamchat whoami` on a cache miss, `gh`, lint and eslint on
  Write), their child CPU and how often they fire;
- start-up CPU and the import breakdown on a quiet host;
- the relay's own idle and per-call memory, which is the baseline for Phase 4;
- the lifecycle chains that hit the dispatch budget (SessionStart after a compaction, PostToolUse after a merge; #457).

**Worked example of measure-first: the scratch sweep (Plan 00656 Task 2.11, on branch `plan-00656-wrapup` until that
lands; its PLAN.md records these timings).** A dry `scratch-sweep` took 64.3 s.
Profiling showed the time went on repeated `git grep` calls, one per scratch root, session sub-root and worktree, plus
`ls-remote`. A shared scan cache, asking git once per run, brought it to 24.4 s; a review follow-up later measured
15.7 s. The fix was algorithmic, not a language change. Rust would have run the same redundant git calls faster and
left most of the waste in place. Every later phase starts the same way: profile, fix the algorithm, then decide whether
a language change still pays.

**Tasks:**

- [ ] ⬜ **Task 1.1**: **The relay double-hop.** Today the hook command runs a bash forwarder, which then runs the Rust
  relay. The coordinator's brief gave about 10 to 12 ms per event. The recorded numbers differ
  ([evidence/forwarder.json](../Completed/00659-evidence-based-rust-roadmap/evidence/forwarder.json), 50 rounds, a Read
  payload, live daemon):

  | Path                          | Wall p50 | Wall p90 | Child CPU p50 |
  | ----------------------------- | -------- | -------- | ------------- |
  | Forwarder, then relay (today) | 14.5 ms  | 15.9 ms  | 8.1 ms        |
  | Relay called directly         | 6.8 ms   | 7.1 ms   | 1.2 ms        |
  | `bash -c true` (floor)        | 2.8 ms   | 3.0 ms   | 2.3 ms        |

  So the forwarder costs about 7.7 ms wall and 6.9 ms CPU per hook event, and about 15 ms wall and 14 ms CPU per tool
  call, because PreToolUse and PostToolUse each run it. For a Read that is more than half the hook latency. It is
  wiring, not a rewrite, and it is already Plan 00652 Task 2.3 (H3); it ships there, and this roadmap tracks it.
  Design: [DESIGN-relay-direct.md](DESIGN-relay-direct.md).

- [x] ✅ **Task 1.2**: A valid live per-call run, with real session fields and each response checked. Done on an
  isolated instance of main, with 900 of 900 responses checked
  ([261213-phase1-measurements-r2.md](subagent-reports/261213-phase1-measurements-r2.md)). A per-call run on the live
  daemon's socket waits until after the v3.80.0 release.

- [ ] 🔄 **Task 1.3**: The live daemon's growth across a working day: hourly RSS samples and `tracemalloc` snapshots.
  RSS done: flat at 275–296 MiB over 11.75 h, with no new high-water mark, and an idle floor of about 4.5 CPU-s and
  0.5 GB of reads an hour, in a burst every 30 minutes
  ([261213-task-1.3-live-day-curve.md](subagent-reports/261213-task-1.3-live-day-curve.md)). The burst is the
  background scratch cleanup each prompt starts (the cron ticks were the only prompts). The daemon itself reads every
  undecided scratch file whole to compute its blob id, with no cache, up to the 256 MiB per-run hashing cap. Most idle
  bursts were exactly 219.3 MiB ([261213-task-1.3-idle-burst.md](subagent-reports/261213-task-1.3-idle-burst.md)).
  `tracemalloc` on an isolated instance
  ([261213-task-1.3-tracemalloc.md](subagent-reports/261213-task-1.3-tracemalloc.md)): about 75 MB of a fresh
  daemon's roughly 110 MB is objects from module imports. Warm-up adds about 6 MB once, and memory then stays flat over
  3,300 calls. The live daemon's extra ~185 MB did not reproduce; on the live daemon it is anonymous heap, shaped like
  glibc's per-thread malloc arenas. Still open: Task 1.9.

- [ ] 🔄 **Task 1.9**: Find what holds the live daemon's extra ~185 MB. First part done
  ([261213-task-1.9-arena.md](subagent-reports/261213-task-1.9-arena.md)). Python objects stay at about 21 MB. The
  arena heaps grow with how many request threads allocate at once (6 heaps with 1 client, 19 with 8, 34 with 16), not
  with the sweeps, which stay flat. An hour's run reached 178 MB against 309 MB live; the live daemon's 12 arena heaps
  hold 135 MB. `MALLOC_ARENA_MAX=2` cut settled memory by 6–33 MB at the same speed. Next: set `MALLOC_ARENA_MAX=2` in
  the daemon launcher and bound the request and handler thread count, each re-measured. The child-process option is
  not supported by the data. Harness: `evidence/phase1/arena_drive.py`.

- [ ] ⬜ **Task 1.8**: Stop the scratch cleanup re-reading the same files on every run: cache each file's blob id
  keyed by (device, inode, size, mtime_ns), and give the prompt-started run a small hashing cap, or skip hashing
  when no undecided entry is due. The failing test first: a second run over unchanged files reads no file content.
  Re-measure the idle burst with `scripts/perf/rss_sampler.py` afterwards. Related to #684, which covers the same
  run's `git grep`.

- [ ] 🔄 **Task 1.4**: The subprocess-spawning handlers: child CPU when they fire, and how often in a real session.
  Measured for every handler the payloads trigger
  ([261213-phase1-tasks-1.4-1.7.md](subagent-reports/261213-phase1-tasks-1.4-1.7.md)). The scratch `git grep` is
  the background scratch cleanup, started at most once per 600 s per repository and after each restart. It greps
  every tracked file at every unmerged branch tip even when nothing is due (about 21 CPU-seconds per run on this
  repository; issue #684). The Stop's 3 s is an intended wait for the transcript to catch up
  ([261213-task-1.4-followup.md](subagent-reports/261213-task-1.4-followup.md)). Still open: the handlers the payloads
  did not trigger (teamchat seat probes, `gh`, eslint).

- [x] ✅ **Task 1.5**: Start-up CPU and the import breakdown on a quiet host, compared with #457's 1.9 s. 1.72 s CPU;
  78% of import time is the daemon's own modules (round 2 report).

- [x] ✅ **Task 1.6**: The relay's idle RSS and per-call memory and latency. 576 KiB while running, nothing resident
  at idle; the relay adds about 1 ms, and the forwarder hop about 6 ms (round 2 report).

- [x] ✅ **Task 1.7**: Commit the benchmark scripts as `scripts/perf/` tools with tests, and record a baseline and a
  budget for each of the four numbers in `CLAUDE/Performance/`. Done, independently reviewed (one blocking finding,
  fixed and re-reviewed); the budget in `CLAUDE/Performance/daemon-budget.json` is recorded but not yet gated. The
  old `evidence/phase1/` benches that start a daemon now refuse to run.

**Worktree provisioning gap (found during round 2):** a plan worktree such as `untracked/worktrees/plugin-system-design`
has no venv of its own, so the pre-push hook warns `resolve_venv: no usable venv found` (the push still goes through).
The bench scripts ran on the workspace venv through `PYTHONPATH`. Any script promoted to `scripts/perf/` (Task 1.7)
must not assume a per-worktree venv, or worktree creation must provision one.

**Exit criteria:** every number above comes from a committed, re-runnable script; each of idle memory, per-call memory,
per-call latency and disk I/O has a recorded baseline and a budget; the forwarder hop is gone and re-measured.

**Does NOT do:** no Rust is written; no handler is rewritten; no optimisation without its before-and-after numbers.

### Phase 2: Plugins, first-party

Plugins break up the monolith: a handler set that only some projects or seats need stops living in every daemon. The
design is [DESIGN.md](DESIGN.md) (v2), with Option A, the Composer model, recommended (§15). It supersedes
[DESIGN-v1.md](DESIGN-v1.md); the reviews are in [subagent-reports/](subagent-reports/). In short: a plugin is a git
repository with a manifest, subscribed in `plugins.require`, pinned by a committed lock, cloned into a gitignored
`plugins/` directory in the daemon install and moved only by `plugins update`. `daemon.min_version` is required and
`daemon.tested_up_to` is advisory, and nothing about a plugin ever blocks a daemon upgrade. A plugin result never ends a
chain, yields to a stricter built-in verdict and never approves a permission request.

Phase 2 comes before the Rust core because it draws the boundary the later phases need. Idle memory is set at start by
imports and handler build (about 84 MB of the 101 MB); only loading less shrinks it, and plugins are how the daemon
loads less. Plan 00659's verdict task also required that a plugin reach Rust only through `plugin_api`, so the plugin API
leaves room for a Rust offload seam (Task 2.6), bundling the two as the owner asked. Room only: the seam's shape is
settled when Phase 3 has a measured function to put behind it, not before.

**Done so far (design):** a dedupe check and a survey of today's plugin machinery; DESIGN-v1; an independent review (2
blockers, 11 should-fix, 5 nits) and a fact-check (43 claims, none refuted); DESIGN.md v2 from the owner's Q15 steer;
a re-review of v2 (1 blocker, 9 should-fix, 4 nits), every finding corrected (DESIGN.md §14).

**Tasks:**

- [ ] ⬜ **Task 2.1**: The owner chooses an option (A recommended) and confirms that Plan 00630's coordinator
  advisories move into the first plugin while every seat guard stays built-in (DESIGN.md §13). Open; see "Open
  decisions".
- [x] ✅ **Task 2.2**: Where the teamchat plugin's repository lives. **Decided by the coordinator** (15:37Z): agree it
  with teamchat's owners. **Working answer** (15:38Z): a hooks-daemon-side repository built on teamchat's versioned JSON
  contract, created through lts-infra's `github_org.yml`. The teamchat team still has to confirm.
- [x] ✅ **Task 2.3**: **Decided by the coordinator**: `init` and `upgrade` offer the teamchat plugin to projects with
  `team_seat.detection: auto`, and never auto-subscribe.
- [x] ✅ **Task 2.4**: **Decided by the coordinator**: one activation mechanism, so `activation` gains a `host:` key and
  Plan 00515's per-host selector builds on it.
- [ ] ⬜ **Task 2.5**: The owner rules on third-party plugin trust. Open; see "Open decisions".
- [ ] ⬜ **Task 2.6**: The plugin loader and `plugin_api`: manifest, namespacing, `rule_prefix` and `moved_rule_ids`,
  version compatibility, the degraded load failure and the `deny` stand-in, the explain-rule lookup, and a reserved
  entry point for calling Rust pure functions. Test-first with a fixture plugin repository.
- [ ] ⬜ **Task 2.7**: A reusable per-handler config and injection pass taken out of `register_all`, plus the chain clamp
  (DESIGN.md §9).
- [ ] ⬜ **Task 2.8**: Seat activation as a per-session pre-filter on a new `any_team_role_armed` helper, with guidance
  through `TeamOnlyGuidance` and SessionStart.
- [ ] ⬜ **Task 2.9**: The `plugins` CLI (`require`, `remove`, `install`, `update`, `status`, `test`), the lock, the
  vendor clones with committed-only loading, and the upgrade tests (DESIGN.md §4, §7, §11).
- [ ] ⬜ **Task 2.10**: The teamchat coordination plugin, moved one handler at a time, each with a `config-changes`
  manifest and a one-release alias.
- [ ] ⬜ **Task 2.11**: A hot-path budget line (Plan 00652) for dispatch with the teamchat plugin loaded, and the
  idle-memory delta from Phase 1's baseline.

**Exit criteria:** the owner has ruled Tasks 2.1 and 2.5; the teamchat plugin runs from a pinned clone in this
repository and one client project; a daemon upgrade over a broken plugin completes; dispatch latency and idle memory are
within the Phase 1 budgets.

**Does NOT do:** no marketplace, discovery service, plugin-to-plugin dependencies or Python dependencies; no third-party
plugins unless Task 2.5 allows them; no out-of-process execution; no Rust; no move of the seat guards out of core.

### Phase 3: Rust pure functions that Python handlers offload to

Python handlers keep their decisions and call stateless Rust functions for the hot parts, as #457's 2026-12-07 delivery
plan describes: one crate built as a Python extension (PyO3 and maturin), prebuilt x86_64 and arm64 wheels from the
existing native-build CI, and golden-decision parity tests against a recorded corpus before each switch-over. The first
candidate is the content scan in `block-secret-file-read`, the one cost that grows with content (Plan 00652 H2, niggle
N467). The scratch-sweep lesson applies first: profile it, fix the algorithm in Python, and port it only if it still
breaks the budget. The first ported function needs only Phase 1's numbers and is called from built-in handlers, so it
may run alongside Phase 2; calling it through `plugin_api` waits for Phase 2's Task 2.6.

- [ ] ⬜ **Task 3.1**: Profile the content scan and land the algorithmic fix, measured.
- [ ] ⬜ **Task 3.2**: If the budget is still broken: the Rust crate, the wheels, the parity corpus and the first function
  behind a thin Python wrapper, callable from built-in handlers and through `plugin_api`.

**Exit criteria:** each ported function beats its Python version on the Phase 1 scripts by enough to matter under
Performance Rule 3 (the binary matrix, the supply chain and a second toolchain counted against it), with identical
decisions on the parity corpus and no long-lived duplicate Python version.

**Does NOT do:** no stateful handler logic in Rust yet; no function ported without a measured win; no change to how a
handler decides.

### Phase 4: A Rust core grown from the relay

The relay is already Rust and already on every event. It becomes the foundation of the fast daemon: first it carries the
protocol and routing work it can do without Python, then it runs the built-in guards whose logic has moved to Rust,
calling the Python daemon only for handlers that are still Python. Stateful handlers are not ruled out of Rust: the
owner warned that denying Rust for complex stateful handlers might shoot the project in the foot. They move when a
measurement says they should.

- [ ] ⬜ **Task 4.1**: A design for the relay as the core: what it answers alone, how it hands an event to the Python
  host, and how the chain clamp and `decided_by` stay identical. Its own plan, from Phase 1–3 numbers.
- [ ] ⬜ **Task 4.2**: The first events answered entirely in Rust, measured against the Phase 1 baseline.

**Exit criteria:** an event type the relay answers alone shows lower latency and lower idle memory than the Phase 1
baseline, with identical decisions on the parity corpus; the Python host still serves every remaining handler.

**Does NOT do:** no big-bang port (Plan 00154's ruling against a full rewrite stands); no change to handler policy while
it moves; no removal of the Python host.

### Phase 5: Python leaves the core; Rust plugins

The built-in handlers move out of the core into first-party plugins, and a plugin can ship as Rust: "remove python from
core and release rust plugins". The Python host becomes a plugin runtime for Python plugins and project handlers,
started only when a project uses one. This is the owner's stated destination, not a design commitment: the Rust build
target's shape is decided only after Phase 4 has shown a Rust-answered event beating the Phase 1 baseline.

- [ ] ⬜ **Task 5.1**: The plugin manifest gains a Rust build target, with the same pinning, lock and compatibility rules
  as Phase 2.
- [ ] ⬜ **Task 5.2**: Built-in handler groups move to first-party plugins, Rust where Phase 1–4 numbers show it pays.

**Exit criteria:** a project with no Python plugins and no project handlers runs without starting a Python interpreter,
and its idle memory and per-call latency meet the Phase 1 budgets.

**Does NOT do:** no forced port of a Python plugin or project handler; no end to Python plugin support; no Rust where
the numbers do not show a win.

## Open decisions (listed, not settled)

These wait on the owner's Q15 answers.

- **Task 2.1, the plugin option** (DESIGN.md §15):
  - **Option A (recommended): the Composer model.** Plugin repositories cloned into a vendor directory, pinned by a
    committed lock, run in-process. For: it is what the owner described, upgrades go through a reviewed lock, a plugin
    never blocks the daemon. Against: new code (CLI, lock, clones, API), and in-process code is trusted, not contained.
  - **Option B: Python distributions in the daemon's virtual environment**, found through entry points. Standard
    versioning and dependencies, but every daemon upgrade rebuilds the environment and must reinstall every plugin,
    which couples plugins to the upgrade the owner said they must never block. Ranked last.
  - **Option C: vendored project handlers.** `plugins sync` copies a pinned repository's handlers into
    `.claude/project-handlers/<plugin>/`. The smallest build and the fallback, but files are copied into every
    subscribing repository, there is no config pass or namespace, and a copy can drift from upstream.
  - Also asked: that Plan 00630's coordinator advisories form the first plugin while seat guards stay built-in.
- **Task 2.5, third-party plugin trust** (DESIGN.md §11). The coordinator recommends **first-party plugins only** in v1.
  The questions:
  - may third-party plugins run in-process in v1, trusted like project handlers, or must they wait for out-of-process
    execution, the one real isolation, which costs a process round-trip per event per active plugin;
  - the trust default: `pinned`, or `signed`, which needs the signed-tag verifier of #586;
  - whether adding a plugin or changing its source needs a cited human approval beyond committed-only loading, since an
    agent that may commit can otherwise add a plugin itself.
- **Settled by the coordinator, recorded for completeness:** Tasks 2.2 to 2.4 above.

## Goals

- One roadmap the owner can read top to bottom: where the daemon is going, in what order and on what evidence.
- Every phase ships on its own, with exit criteria and a stated "does NOT do".

## Non-Goals

- No code in this plan. Phase 2 to 5 build work becomes child plans, or tasks in Plan 00652 where it already lives.
- No change to the ccy supervisor's plugins (Plan 00487) or Claude Code's own plugins (Plan 00468).

## Related

- **GitHub #457**, "Performance and resource-efficiency push: measure, trim, then Rust on evidence" (open): the owner's
  original request, the 2026-12-07 Rule 1 revision and the v3.77.0 baselines.
- **Plan 00659**, [evidence-based Rust roadmap](../Completed/00659-evidence-based-rust-roadmap/PLAN.md): superseded,
  folded in here. Its measurements and evidence stay in that folder.
- **Plan 00652** (hot-path performance): owns Task 1.1's fix (its Task 2.3, H3) and the content-scan hot spot (H2).
- **Plan 00656** Task 2.11: the scratch-sweep scan cache, the worked example in Phase 1.
- **Plan 00630** (teamchat coordinator behaviours), **Plan 00497** (the hooks-daemon Claude Code mod, a different layer)
  and **Plan 00515** (per-host overlays, building on Task 2.4).
- `CLAUDE/Performance/README.md`: Rule 1, superseded as described in "Vision".

## Success Criteria

- [x] DESIGN.md meets every requirement in the owner's Q15 steer, citing today's code, and every review finding is
  answered (DESIGN.md §14).
- [x] The roadmap states the vision, the phases with exit criteria and "does NOT do", and the open decisions.
- [ ] Tasks 2.1 and 2.5 are ruled by the owner and recorded here.
- [ ] Phase 1's missing numbers are measured and each has a baseline and a budget.
- [ ] This plan changes no config, so nothing goes to the pending-release holding area
  (`CLAUDE/UPGRADES/UNRELEASED/`). Each child plan that changes config records its own manifest there.

## Delivery & Milestones

- Design v1: `c140269d5`. Review `bc21cf243` and fact-check `9e3c4bfeb`.
- Design v2: `e6de8aa06`. Re-review `6bfbe5f91`. Corrections `2f8bed4de`.
- Plan 00659 folded in as Phase 1 and the Rust phases: on branch `plan/plugin-system-design`.
