# Plan 00658: plugin system design

**Status**: In Progress
**Created**: 2026-12-11
**Owner**: dev
**Priority**: Medium
**Recommended Executor**: Opus
**Execution Strategy**: Single-Threaded

## Overview

The owner's idea, relayed by the team coordinator as job W8: projects that use the hooks daemon can subscribe to one or
more first-party or third-party **plugins**. A plugin is a packaged set of handlers, config and guidance. Plugins sit
between the daemon's built-in handlers and a project's own handlers. The teamchat coordination handlers are the model
case: only some seats need them, but every seat of that kind needs the same ones. One central version beats both
bloating the daemon and hand-syncing project handlers between repositories.

This plan is the **design proposal only**; it writes no code. The design, with citations to today's code, is in
[DESIGN.md](DESIGN.md). It starts from what exists: the `plugins:` config section and its single-file loader (issues
#17, #44, #171), project handlers, and the upgrade path. Once the owner has ruled (Phase 2), each build step becomes its
own child plan.

**Recommendation: Option A.** A plugin package is a directory with a `plugin.yaml` manifest, loaded once at daemon
start. First-party packages ship inside the daemon repository and upgrade with it. Third-party packages come from a git
source pinned by commit in a lock file. Plugin handlers go through the same config pass as built-ins. Names are
namespaced. Seat scope is judged per event through the existing cached seat gate. A broken optional package degrades
health instead of stopping the daemon.

- Option C (vendored project handlers) is the smaller fallback.
- Option B (Python distributions in the daemon's virtual environment) is last, because a shared environment defeats
  failure isolation.

The ranking and reasons are in [DESIGN.md §11](DESIGN.md#11-options-ranked).

The dedupe check ([report](subagent-reports/261211-hooks-daemon-plan-dedupe-scout.md)) found two related live plans:

- **Plan 00630** owns the teamchat coordinator behaviours and builds them into core. Moving them is the owner's call
  (Task 2.1), and should wait for its open children.
- **Plan 00497** (the hooks-daemon Claude Code mod) is a different layer, a Claude Code mod rather than daemon handlers.
  This design adopts its "deployed by the daemon" rule for first-party packages and its "not protection" rule for what
  may be opt-in.

## Goals

- A design for daemon plugin packages that answers each of the coordinator's questions, with today's code cited:
  - what a package is;
  - distribution, pinning, updates, trust and signing;
  - subscription and seat-scoped activation;
  - precedence between built-in, plugin and project handlers;
  - hot-path cost;
  - failure isolation;
  - the teamchat migration.
- Two or three options, ranked, with a recommendation.
- The decisions the owner has to make, stated so each can be answered on its own.

## Non-Goals

- No code, config or schema change in this plan. Building it is the child plans of Phase 3.
- No change to the ccy supervisor's plugins (Plan 00487) or to Claude Code's own plugins (Plan 00468).
- No marketplace or discovery service. A source is a git URL the project names.

## Tasks

### Phase 1: Design

- [x] ✅ **Task 1.1**: Dedupe check against the live plans, with completed prior art: 00024, 00063, 00423, 00482,
  00494, 00497, 00515, 00589, 00630, 00652.
- [x] ✅ **Task 1.2**: A cited survey of today's `plugins:` section, loader, project handlers, registry, rules,
  config injection, upgrade path and the teamchat seat handlers.
- [x] ✅ **Task 1.3**: Write [DESIGN.md](DESIGN.md): package shape, distribution and trust, subscription, seat scope,
  precedence, failure isolation, hot path, teamchat migration, three ranked options.
- [ ] ⬜ **Task 1.4**: An independent review of DESIGN.md, with the fact-checker run over its `path:line` claims.

### Phase 2: Owner decisions

- [ ] ⬜ **Task 2.1**: Choose an option (A recommended), and confirm that the teamchat coordination behaviours of Plan
  00630 move into the first package.
- [ ] ⬜ **Task 2.2**: Decide where the two teamchat safety guards live. They are `human_approval_check` and
  `host_seat_lane_guard`. Built-in is recommended (DESIGN.md §10). The alternative is the package as a default
  subscription for seats with `team_seat.detection: auto`.
- [ ] ⬜ **Task 2.3**: Decide whether package `activation` also owns the per-host selector of Plan 00515, so there is one
  activation mechanism instead of two.
- [ ] ⬜ **Task 2.4**: Decide the third-party trust default: `pinned` (the committed lock is the review) or `signed`.
  `signed` needs the Plan 00625 Phase 9 signature check.

### Phase 3: Build (child plans, created after Phase 2)

- [ ] ⬜ **Task 3.1**: Package loader: manifest, namespacing, `rule_prefix` check, degraded-health load failure,
  `required` and `guard` fail-fast. Built test-first with a fixture package.
- [ ] ⬜ **Task 3.2**: Plugin handlers through `register_all`'s config and injection pass; the
  `plugins.<name>` options and handler overrides.
- [ ] ⬜ **Task 3.3**: Seat-scoped activation through `team_role_gate`, with the guidance of a seat-scoped package
  routed to SessionStart instead of the shared CLAUDE.md block.
- [ ] ⬜ **Task 3.4**: `plugins sync` and `plugins update`, the lock file, the cache and the tree-hash check at start.
  The signature check is shared with Plan 00625 Phase 9.
- [ ] ⬜ **Task 3.5**: The `teamchat-coordination` package: move handlers one at a time, keep a name alias for one
  release, and add a `config-changes` manifest so upgrades rewrite the moved keys.
- [ ] ⬜ **Task 3.6**: A hot-path budget line (Plan 00652) for dispatch with the teamchat package loaded.

## Success Criteria

- [x] DESIGN.md answers every point of the coordinator's brief, citing today's code.
- [x] Three options are ranked, with a recommendation and the reasons for the ranking.
- [ ] The review in Task 1.4 finds no refuted claim left uncorrected.
- [ ] The owner has ruled on Tasks 2.1 to 2.4, and each ruling is recorded in this plan.
- [ ] This design proposal changes no config, so nothing goes to the pending-release holding area
  (`CLAUDE/UPGRADES/UNRELEASED/config-changes/`). Each Phase 3 child plan that changes config records its own manifest
  there.

## Delivery & Milestones

- Design proposal: DESIGN.md on branch `plan/plugin-system-design`.
