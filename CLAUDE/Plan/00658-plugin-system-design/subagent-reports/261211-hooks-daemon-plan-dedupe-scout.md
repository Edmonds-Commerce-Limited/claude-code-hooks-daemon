Checked 81 live plans (caller stated about 74). The difference is 7 plans, and I can't account for it. Every root folder with a PLAN.md has a non-terminal status: 9 Dormant, the rest Not Started, Blocked or In Progress. Dormant plans count as live under the scout rule, and excluding them gives 72, so that doesn't explain the gap either. Please compare your list against the root folders.

Coverage caveat: I read the status line of all 81, but read the Overview of only 10 live plans (00497, 00467, 00526, 00515, 00633, 00636, 00630, 00482, 00652, 00575). Those 10 are where the overlap is, but the other 71 were not read beyond their status.

## Live plan candidates

Plan 00630 — Coordinator-level skills, ccy-teams aware (umbrella) (In Progress)
  Overlap: The teamchat seat-gated coordinator behaviours that your proposal would migrate into a plugin are the subject of 00630 and its children (00631 to 00637). Those children build them inside the daemon core, behind config keys, gated on the seat's role or duty. The DESIGN.md is explicit that the daemon stays "aware but not dependent" of teamchat.
  Relationship: same deliverable

Plan 00497 — Hooks daemon mod (Not Started)
  Overlap: A single daemon-deployed bundle of features switched from `hooks-daemon.yaml`, with awareness of plugin hooks that can override or silence the daemon. That is the packaging and precedence surface your proposal describes.
  Relationship: subset
  Conflict: 00497 states the mod is "deployed by the daemon… There is no marketplace" and allows one mod only. Your proposal wants git-source distribution, a version, a lock file and third-party signing. Those are opposed on distribution.

Two adjacent live plans I left out as non-overlapping, but the proposal should read them: 00467 (Blocked) proposes a recommended-plugins mechanism for client projects, which is a distribution surface. 00526 (Not Started) is the supervisor's own plugin API 1.0 to 1.1, a separate plugin system.

Verdict: **merge into the existing plan**. Take the teamchat migration out of this proposal and make it depend on 00630, since 00630 owns those behaviours. Treat 00497 as the first existing mod to reconcile, not a parallel design.

## Prior art (completed plans)

Grepped 548 archived plans.
Grep hits: 11. I opened the Overview of 9 of them and did not open 00006 or 00025. Hits marked * are the ones this proposal must respect.

Plan 00494 — Claude Code mods review (Complete) *
  Built: A reviewed and owner-ruled design for the single hooks-daemon mod: one mod only, never for protection, ccy supervisor kept out, daemon-deployed with no marketplace. The owner ruling is recorded in 00483's OWNER-RULINGS A2. You did not list 00494, but 00497 builds directly from it.

Plan 00024 — Plugin system fix (Complete) *
  Built: The path-based `plugins:` config loader, integrated into the daemon lifecycle. Its Overview places marketplace, discovery and hot-reload out of scope.

Plan 00063 — Fail-fast plugin handler audit (Complete) *
  Built: The daemon fails fast on a misconfigured plugin handler, verified by the plugin loader tests. Failure isolation in the proposal has to reconcile with this.

Plan 00589 — Explain-rule covers plugin handlers (Complete) *
  Built: A plugin that fails to load contributes no rules, is logged, and does not break lookup for library or project handlers. This is an existing failure-isolation precedent.

Plan 00423 — Per-handler scope main/sub (Complete) *
  Built: Per-handler scope (ALL, MAIN or SUB) keyed on subagent metadata. This is the nearest existing role-scoped activation key, and the proposal's seat scoping should reuse or extend it.

Plan 00041 — Project-level handlers first-class DX (Complete)
  Built: Convention-based discovery, scaffolding, validation and the `project_handlers:` config path.

Plan 00034 — Library/plugin separation (Complete)
  Built: Moved a project-specific handler out of the library into the plugin system, and added a separation check to QA.

Plan 00040 — Playbook generator plugin support (Complete)
  Built: Plugin handlers included in generated acceptance playbooks.

Plan 00038 — Library handler over-fitting (Cancelled, superseded by 00045)
  Built: Nothing; it was cancelled. It is listed only because it is a hit.

Plan 00499 — Write-protected paths (Complete)
  Built: A write-protection guard. It is listed only because it is a hit.

## Decisions the proposal must respect

- 00494 and 00497: one mod, never for protection, the ccy supervisor stays out, daemon-deployed with no marketplace.
- 00063: misconfigured plugin handlers fail fast. This has to be reconciled with the failure-isolation requirement.
- 00589: a failing plugin contributes nothing and does not break the library or project lookup.
- 00423: existing main/sub scope keys are the precedent for seat scoping.
- 00482 (live, Not Started): handler crashes must not turn a safety guard off, which is the safety-versus-advisory split that failure isolation must follow.
- 00652 (live, In Progress): the hot path is measured and budgeted in `CLAUDE/Performance/hot-path-budget.json`. Plugin dispatch cost has to fit that budget.
- 00515 (live, Not Started): per-host handler overlays would be a second selector mechanism beside any seat scoping. Decide which one owns activation before building either.