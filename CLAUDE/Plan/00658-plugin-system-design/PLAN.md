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
between the daemon's built-in handlers and a project's own handlers. Teamchat coordination is the model case: only some
seats need it, but every seat of that kind needs the same handlers.

The owner's steer (hooks-daemon Q15, 2026-12-11 15:24Z), verbatim. The coordinator asked that it be treated as the
requirements:

> so the idea here would be a bit like hooks daemon itself - the repo is third party, versioned, pulled and upgraded
> via a formal process never ad hoc, with an upgrade system. We would need to confirm that plugins have a hooks daemon
> version compatibility, I'd suggest min version is required, max tested version which shows where it was tested and
> shown ok but it does not block hooks daemon being upgrade - you just know what if you go beyond max tested AND you
> find bugs then chances are its because the plugin needs a fix -never block hooks daemon upgrades though
>
> plugins subscription should be very muh like php composer - model on this, but no need for too much gfancy
> features, sohuld be able to track a custom branch or a tag though - but a vendor /plugins/ dir within hooks daemon
> install where the plguin repos get cloned normaly to the latest tag
>
> these are just ideas - think it all through, look for prior art etc, think about security

This plan is the **design proposal only**; it writes no code. The design is [DESIGN.md](DESIGN.md) (v2). It supersedes
[DESIGN-v1.md](DESIGN-v1.md) after an independent review
([report](subagent-reports/261211-design-review-opus.md)) and a fact-check
([report](subagent-reports/261211-hooks-daemon-plan-fact-checker.md)). Once the owner has ruled (Phase 2), each build
step becomes its own child plan.

**Recommendation: Option A, the Composer model.**

- **What a plugin is:** a git repository with a `hooks-daemon-plugin.yaml` manifest.
- **Subscribing:** a project names the plugin under `plugins.require`, with a version constraint (a tag range or
  `dev-<branch>`).
- **Pinning and install:** a committed lock file pins each plugin to a commit. `hooks-daemon plugins install` clones it
  into `plugins/<name>/` inside the daemon install (`.claude/hooks-daemon/plugins/` in a client project), which is
  ignored by git so daemon upgrades never touch it. Only pins committed to the lock are loaded.
- **Updating:** only `plugins update` moves a pin. It shows the commit log for review and rewrites the lock, which is
  then reviewed like any other change.
- **Version compatibility:** a required `daemon.min_version` and an advisory `daemon.tested_up_to`. Nothing about a
  plugin ever blocks a daemon upgrade or stops the daemon.
- **Loading and seat scope:** everything is loaded once, at daemon start. Seat scope is a per-session pre-filter from
  the cached seat probe, so there is no extra config load per event.
- **Protection stays built-in:** a plugin's result never ends a hook chain, always yields to a stricter built-in
  verdict, and can never approve a permission request. All seat guards stay in the daemon, so the teamchat plugin
  carries coordinator advisories only.

Option C, vendored project handlers, is the smaller fallback. Option B, Python packages in the daemon's virtual
environment, is last, because it ties plugins to daemon upgrades. Security, the honest threat model and prior art
(Composer, pre-commit, asdf, Go modules, Terraform, VS Code and WordPress, Claude Code marketplaces) are in DESIGN.md
§11 and §12.

**Related live plans:**

- **Plan 00630** owns the teamchat coordinator behaviours and builds them into core. The move waits for its open
  children.
- **Plan 00497**, the hooks-daemon Claude Code mod, is a different layer. Its "not protection" rule is applied here.
- **Plan 00515** (per-host overlays) would be a second selector. Task 2.4 asks which mechanism owns activation.

## Goals

- A design for daemon plugins that meets the owner's steer (DESIGN.md §1, R1 to R8). It covers:
  - what a plugin is, with its config schema, rules, docs and guidance;
  - Composer-style subscription, pinning and updates;
  - version compatibility that never blocks an upgrade;
  - seat-scoped activation;
  - precedence;
  - hot-path cost;
  - failure isolation;
  - security;
  - prior art;
  - the teamchat migration.
- Three options, ranked, with a recommendation.
- The decisions the owner has to make, each answerable on its own.

## Non-Goals

- No code, config or schema change in this plan. Building it is the child plans of Phase 3.
- No change to the ccy supervisor's plugins (Plan 00487) or to Claude Code's own plugins (Plan 00468).
- No marketplace, discovery service, plugin-to-plugin dependencies or Python dependencies in v1.

## Tasks

### Phase 1: Design

- [x] ✅ **Task 1.1**: A dedupe check against the live plans, and the completed prior art.
- [x] ✅ **Task 1.2**: A cited survey of today's `plugins:` section, loader, project handlers, registry, rules, config
  injection, upgrade path and teamchat seat handlers.
- [x] ✅ **Task 1.3**: [DESIGN-v1.md](DESIGN-v1.md).
- [x] ✅ **Task 1.4**: An independent review (2 blockers, 11 should-fix, 5 nits) and a fact-check (43 claims, none
  refuted).
- [x] ✅ **Task 1.5**: [DESIGN.md](DESIGN.md) v2: the owner's steer, the Composer model, security, prior art, and every
  review finding answered (DESIGN.md §14).
- [x] ✅ **Task 1.6**: A re-review of v2 by an independent reviewer
  ([report](subagent-reports/261211-design-v2-review-opus.md)): 1 blocker, 9 should-fix and 4 nits.
- [x] ✅ **Task 1.7**: Every re-review finding corrected in DESIGN.md (§14). The blocker: the chain keeps the first
  restrictive result, so the clamp now also decides which result wins.

### Phase 2: Owner decisions

- [ ] ⬜ **Task 2.1**: Choose an option (A recommended), and confirm that the coordinator advisories of Plan 00630 move
  into the first plugin, while every seat guard stays built-in (DESIGN.md §13).
- [x] ✅ **Task 2.2**: Where the teamchat plugin's repository lives. **Decided by the coordinator** (2026-12-11
  15:37Z): agree the repository with teamchat's owners. **Working answer** (coordinator, 15:38Z, from lts-ops' view via
  .2): a hooks-daemon-side repository. Teamchat owns its versioned JSON contract, and the plugin is built on that
  contract. A new organisation repository is created through lts-infra's `github_org.yml`. The teamchat team still has
  to confirm this.
- [x] ✅ **Task 2.3**: Whether `init` and `upgrade` offer the teamchat plugin. **Decided by the coordinator**: offer
  it at install and upgrade to projects with `team_seat.detection: auto`, never auto-subscribe.
- [x] ✅ **Task 2.4**: Whether plugin `activation` also owns Plan 00515's per-host selector. **Decided by the
  coordinator**: one activation mechanism, so `activation` gains the `host:` key and 00515 builds on it.
- [ ] ⬜ **Task 2.5**: Whether third-party plugins may run in-process in v1, trusted like project handlers, or must
  wait for out-of-process execution (DESIGN.md §11). Also:
  - the trust default: `pinned`, or `signed`, which needs #586;
  - whether adding a plugin, or changing a plugin's source, needs a cited human approval beyond committed-only
    loading. An agent that may commit can otherwise add a plugin itself.

### Phase 3: Build (child plans, created after Phase 2)

- [ ] ⬜ **Task 3.1**: The plugin loader and `plugin_api`: manifest, namespacing, `rule_prefix` and `moved_rule_ids`,
  version compatibility, the degraded load failure and the `deny` stand-in, and the explain-rule lookup. Built
  test-first with a fixture plugin repository.
- [ ] ⬜ **Task 3.2**: A reusable per-handler config and injection pass taken out of `register_all`, for plugin
  handlers. Plus the chain clamp (DESIGN.md §9): plugin results never end a chain, yield to a stricter later result
  in the loop and the timeout path, and never approve a permission request.
- [ ] ⬜ **Task 3.3**: Seat activation as a per-session pre-filter on a new generic `any_team_role_armed` helper,
  with guidance through `TeamOnlyGuidance` and SessionStart.
- [ ] ⬜ **Task 3.4**: The `plugins` CLI (`require`, `remove`, `install`, `update`, `status`, `test`), covering:
  - the lock and its staleness hash;
  - the vendor clones under `$DAEMON_DIR/plugins/`, checked against the lock at start, with committed-only loading;
  - the `/plugins/` gitignore and `.git/info/exclude` entry;
  - upgrade tests in both modes: across a rollback, and over a broken plugin (the upgrade completes);
  - the config and source fingerprints;
  - the source-change refusal;
  - `install` called from install, upgrade and provision, where a failure is a warning.
- [ ] ⬜ **Task 3.5**: The teamchat coordination plugin. Handlers move one at a time, each with a `config-changes`
  manifest and an alias for one release.
- [ ] ⬜ **Task 3.6**: A hot-path budget line (Plan 00652) for dispatch with the teamchat plugin loaded.

## Success Criteria

- [x] DESIGN.md meets every requirement in the owner's steer and every point of the coordinator's brief, citing
  today's code.
- [x] Three options are ranked, with a recommendation and its reasons.
- [x] Every finding from the review and the fact-check is answered (DESIGN.md §14).
- [x] Every finding of the re-review in Task 1.6 is corrected, its blocker included (DESIGN.md §14).
- [ ] Tasks 2.1 to 2.5 are each ruled and recorded in this plan. The coordinator settled 2.2 to 2.4. The owner has
  2.1 and 2.5 in Q15, where the coordinator recommended first-party plugins only in v1.
- [ ] This design changes no config, so nothing goes to the pending-release holding area
  (`CLAUDE/UPGRADES/UNRELEASED/config-changes/`). Each Phase 3 child plan that changes config records its own manifest
  there.

## Delivery & Milestones

- Design v1: `c140269d5`. Review `bc21cf243` and fact-check `9e3c4bfeb`.
- Design v2: `e6de8aa06`. Re-review `6bfbe5f91`. Corrections: DESIGN.md on branch `plan/plugin-system-design`.
