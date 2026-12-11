# Plan 00658 design (v2): daemon plugins

This is the design behind Phase 2 of [PLAN.md](PLAN.md), the architecture roadmap. It supersedes [DESIGN-v1.md](DESIGN-v1.md). Three things changed it:

- the owner's steer (§1);
- the independent review of v1 ([261211-design-review-opus.md](subagent-reports/261211-design-review-opus.md));
- the fact-check ([261211-hooks-daemon-plan-fact-checker.md](subagent-reports/261211-hooks-daemon-plan-fact-checker.md)).

A re-review of v2 ([261211-design-v2-review-opus.md](subagent-reports/261211-design-v2-review-opus.md)) found one
blocker, nine should-fix and four nits, all corrected in place. §14 maps every finding from both reviews to where
the design now answers it.

Facts about today's code are cited `path:line`, where `src/` means `src/claude_code_hooks_daemon/`. They come from a
read-only survey of `origin/main` ([survey](subagent-reports/261211-plugin-machinery-survey-opus.md)) and from the two
reviews. Anything this design adds is marked as new work and points to its Phase 2 task (Tasks 2.6 to 2.11).

## 1. The brief

**The owner's idea**, relayed by the team coordinator as job W8:

> a plugin system - whereby projects who use hooks daemon can also load one ore more first or third party "plugins"
> these are sets of handlers and config etc which are packaged up and can be subscribed to. They are between project
> level custom handlers and hooks daemon built in handlers the teamchat coordination is a perfect examlpe of a plugin
> candiate - only relevant to certain seats but generically relevant to all of those - so a single centralised version
> makes sense instead ogf bloating hooks daemon or having manual project level handlers kept in sync somehow. think
> about this and consider how it could be done and how it would work

**The owner's steer** (hooks-daemon Q15, 2026-12-11 15:24Z, relayed verbatim by the coordinator, who asked that it be
treated as the requirements):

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

**The requirements this design takes from that:**

| #   | Requirement                                                                                                                                                                          |
| --- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| R1  | A plugin is its own versioned git repository, first party or third party alike, pulled and updated only through a formal process.                                                    |
| R2  | A subscription works like Composer: a version constraint in config, an exact pin in a lock file, explicit `install` and `update`. It tracks a tag or a custom branch. Nothing fancy. |
| R3  | Plugin repositories are cloned into a vendor `plugins/` directory inside the daemon install, by default at the latest tag that fits the constraint.                                  |
| R4  | A plugin declares a **required** minimum daemon version and an **advisory** maximum tested version.                                                                                  |
| R5  | **Nothing about a plugin ever blocks a daemon upgrade**, or stops the daemon from running.                                                                                           |
| R6  | Seat-scoped plugins (teamchat coordination) act only on the seats they are for.                                                                                                      |
| R7  | No extra config loads per event (the owner's hot-path priority).                                                                                                                     |
| R8  | Prior art is surveyed (§12) and security is thought through (§11).                                                                                                                   |

## 2. What exists today

| Area             | Today                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| ---------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Unit             | One `.py` file, one Handler class, one event (`src/plugins/loader.py:135-159`, `:323`). No package, manifest or version.                                                                                                                                                                                                                                                                                                                                                                         |
| Config           | `PluginsConfig{paths, plugins}` with `extra="allow"` (`src/config/models.py:626-640`). `PluginConfig{path, event_type, handlers, enabled}` (`:570-623`); nothing reads `handlers`.                                                                                                                                                                                                                                                                                                               |
| Loading          | Once, at daemon start, after the built-ins (`src/daemon/controller.py:378-404`). Never per event.                                                                                                                                                                                                                                                                                                                                                                                                |
| Load failure     | Raises `RuntimeError`, so the daemon refuses to start (`src/plugins/loader.py:337-344`, Plan 00063).                                                                                                                                                                                                                                                                                                                                                                                             |
| Handler config   | `apply_handler_config` and the injection of `_branches`, `_team_seat`, `_scratch` and the rest run only inside `register_all`, which walks only the built-in handler directory (`src/handlers/registry.py:632-934`, `:690-697`).                                                                                                                                                                                                                                                                 |
| Names            | A duplicate name logs an error and both copies stay registered; plugins get no name check (`src/core/chain.py:542-564`).                                                                                                                                                                                                                                                                                                                                                                         |
| Chain            | Sorted by (slow-sweep tag, priority, name) (`src/core/chain.py:71-76`). A terminal DENY, ASK or DEFER ends the chain (`:1170-1177`). On PermissionRequest a terminal ALLOW also ends it (`src/core/router.py:24`).                                                                                                                                                                                                                                                                               |
| Rules and docs   | `explain-rule` and `explain-handler` load plugin handlers, and a plugin that fails contributes nothing (`src/rule_explain/lookup.py:116-224`, Plan 00589). The `<hooksdaemon>` block is built by `ClaudeMdInjector` (`src/core/claude_md_injector.py`) from every handler the controller collects (`src/daemon/controller.py:451-480`).                                                                                                                                                          |
| Project handlers | Found in directories. A broken file is skipped and shown as degraded health (`src/handlers/project_loader.py:377-392`; `src/daemon/controller.py:947-979`). A built-in wins a name clash (`:906-917`).                                                                                                                                                                                                                                                                                           |
| Fingerprints     | The config fingerprint hashes the `Config` model dump (`src/daemon/source_fingerprint.py:122-137`). The source fingerprint covers the daemon package and the project-handlers directory (`:112-119`).                                                                                                                                                                                                                                                                                            |
| Upgrade          | The daemon install is a git clone at `.claude/hooks-daemon`, checked out at a release tag by `scripts/upgrade.sh`. Its Step 7 `ensure_venv` rebuilds the virtual environment when the version stamp is stale (`scripts/upgrade_version.sh`). Unattended upgrade refuses a clone with untracked files (`scripts/upgrade.sh:1116-1123`) and resets the clone hard (`:1631`). Signed-tag verification is not built (`UNATTENDED_SIGNATURE_GATE_WIRED = False`); its live home is GitHub issue #586. |
| Seat detection   | `src/utils/teamchat_seat.py` (`teamchat whoami --json`, cached by `SeatContextResolver` for `team_seat.resolve_ttl_seconds`, 60 by default). `src/utils/team_role_gate.py` provides a per-action `role_gate` that needs the action's team, a `duty_gate` that covers any team the seat holds, and `coordinator_advisory_armed`, which also covers any held team (`:105-153`). Team-only guidance: `TeamOnlyGuidance` (`src/utils/teamchat_seat.py:919`).                                         |

**"Plugin" already has two other meanings here.** The ccy supervisor has worker plugins (Plan 00487,
`--plugin NAME=WORKER.PY`). Claude Code has marketplace plugins (Plan 00468, `CLAUDE/ClaudeCodePlugins.md`). This design
says **daemon plugin** wherever the bare word could be misread. The existing single-file `plugins.plugins` entries are
called **legacy plugin entries**. They keep working unchanged.

## 3. What a daemon plugin is

A daemon plugin is a git repository with a manifest, `hooks-daemon-plugin.yaml`, at its root:

```
hooks-daemon-plugin-teamchat/
  hooks-daemon-plugin.yaml
  handlers/
    session_start/coordinator_conduct.py
    session_start/coordinator_board.py
    user_prompt_submit/owner_directives_register.py
  config_schema.py        # optional: a pydantic model for the plugin's options, extra="forbid"
  docs/                   # optional: agent docs that explain-handler links to
  tests/                  # the plugin's own tests, run by `hooks-daemon plugins test <name>`
```

**The manifest's fields:**

- **name**: a slug. It namespaces the plugin's handlers (`<name>:<handler>`) and its config (§5).
- **daemon.min_version** (required): the oldest daemon this plugin runs on (R4). The plugin is not loaded on an older
  daemon (§7).
- **daemon.tested_up_to** (optional, advisory): the newest daemon this release was tested on. Running past it is
  allowed and reported (§7).
- **rule_prefix**: the prefix every new rule ID must carry, for example `R-TC-`. The loader refuses an ID without it.
  It also refuses a prefix that a built-in or another loaded plugin already uses.
- **moved_rule_ids**: rule IDs this plugin took over from the daemon. The daemon keeps a table of the IDs it has handed
  to a named plugin. Only that plugin can claim them, so a migrated rule keeps its ID and no third party can take it.
- **events**: the events the plugin's handlers subscribe to. The loader checks it against the handler directories.
- **guards_tools**: for a `guard` plugin, the tool names its guards judge, for example `[Bash]`. This is the scope of
  the per-plugin fail-closed stand-in (§8).
- **activation**: optional, a seat pre-filter (§6).
- **kind**: `advisory` or `guard`. A `guard` plugin has at least one handler that can deny. Only a `guard` plugin may
  choose the `deny` load-failure stand-in (§8). `kind` does not change seat activation (§6).

**What a plugin may ship, in v1:** handlers, rules, CLAUDE.md guidance, an options schema, docs and tests. Skills, agents
and `.claude/rules` assets, which the daemon syncs for its own core through `_sync_agent_assets`, are left out of v1.
Adding them is a later plan.

**The plugin API (new work, Task 2.6).** A plugin imports only from `claude_code_hooks_daemon.plugin_api`, a
re-export of the supported surface:

- `Handler`, `HookResult`, `Decision` and `Priority`;
- the seat context and the `team_role_gate` helpers;
- the rule types.

A test pins that surface, so the daemon cannot break it without noticing. `plugins install` warns about any import from
outside it, because that is where a daemon upgrade can break a plugin. `daemon.min_version` is the plugin's statement
that it was written against the surface as of that version.

## 4. Subscription, install and update: the Composer model

Each part maps onto its Composer counterpart.

| Composer                                           | Daemon plugins                                                                                                                                                                                                                                  |
| -------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `composer.json` `require`                          | `plugins.require` in `.claude/hooks-daemon.yaml`                                                                                                                                                                                                |
| `composer.lock` (exact `reference` per package)    | `.claude/hooks-daemon-plugins.lock` (exact commit per plugin), committed                                                                                                                                                                        |
| `vendor/`                                          | `$DAEMON_DIR/plugins/<name>/`, a full clone checked out at the locked commit (R3)                                                                                                                                                               |
| `composer install` (from the lock)                 | `hooks-daemon plugins install`                                                                                                                                                                                                                  |
| `composer update [pkg]` (re-resolve, rewrite lock) | `hooks-daemon plugins update [<name>]`                                                                                                                                                                                                          |
| `composer require` / `remove`                      | `hooks-daemon plugins require <name> <source> [<constraint>]` / `plugins remove <name>`; with no constraint, `require` writes `^<latest tag>`, as Composer does                                                                                 |
| `composer outdated`                                | `hooks-daemon plugins status` (lock against constraint, newer tags, and daemon compatibility per plugin)                                                                                                                                        |
| `dev-<branch>`                                     | `version: dev-<branch>` tracks a branch; the lock still records the commit                                                                                                                                                                      |
| lock `content-hash`                                | The lock records a hash of `plugins.require`. A mismatch shows "lock out of date: run `plugins update`"                                                                                                                                         |
| `config.allow-plugins` (Composer 2.2)              | By analogy only: Composer's list is a second allowlist beyond `require`, for packages that run code inside Composer. Every daemon plugin runs code, so the `require` entry itself is the explicit allowing. No discovery, no transitive plugins |

**The config:**

```yaml
plugins:
  require:
    teamchat-coordination:
      source: https://github.com/Edmonds-Commerce-Limited/hooks-daemon-plugin-teamchat.git
      version: "^1.2"            # or "1.2.4", "~1.2", ">=1.2 <2", or "dev-main"
      options:                   # validated against the plugin's config_schema.py
        board_window: 20
      handlers:
        coordinator_board: {enabled: false}
      on_load_failure: degrade   # or "deny" (§8)
  # legacy single-file entries, unchanged:
  paths: []
  plugins: []
```

Each `require` entry is its own model with `extra="forbid"` for its own keys (`source`, `version`, `options`,
`handlers`, `on_load_failure`). Package names are keys under `require`, so no package can collide with `paths`,
`plugins` or a future top-level key. `options` is kept as a raw mapping in `Config`. The plugin loader validates it
against the plugin's `config_schema.py` at daemon start, and a misspelt option degrades that plugin only (§8). Plugin
code is therefore never imported by a `Config` load, which every CLI command performs, and no plugin problem can fail
one.

**What the commands do:**

- `install` reads the lock and, for each plugin, clones the source if needed. It then checks out the locked commit
  (detached).
  - The daemon's `install`, `upgrade` and `provision` run it, so a fresh checkout or machine gets the plugins the lock
    names.
  - **Inside them, a failure is a warning, never a failed step (R5).** That covers a network fault, a deleted
    repository, or a force-pushed branch whose locked commit is gone. The plugin then degrades at start (§8).
  - It never changes the lock.
- `update` re-resolves within each constraint.
  - A tag constraint picks the highest matching tag, and only among tags whose manifest `daemon.min_version` is no newer
    than the running daemon, as Composer checks platform requirements. A branch constraint picks the branch's tip.
  - For each plugin that moved, it prints the source, the old and new commits, `git log --oneline old..new` and a
    diffstat, then rewrites the lock.
  - The lock change is committed and reviewed like any code change. That is the formal update process R1 asks for.
- Neither command ever runs on an event or at daemon start, so a network fault can never break a hook.

**What v1 leaves out, per "no need for too much fancy features":**

- plugin-to-plugin dependencies, so no solver;
- Python dependencies (a plugin uses the standard library and the plugin API only);
- a package index (a source is a git URL);
- dist archives (only git clones);
- install scripts.

**The vendor directory sits inside the daemon install (R3) without breaking upgrade.** It is `$DAEMON_DIR/plugins/`,
the one rule the loader and the CLI use:

- **Client mode:** `.claude/hooks-daemon/plugins/`.
- **Self-install mode:** `$DAEMON_DIR` is the project root (`scripts/upgrade.sh:1177-1179`), so the directory is
  `<repo>/plugins/`.

Two ignore rules keep git from seeing it:

- The daemon repository's `.gitignore` gains a root-anchored `/plugins/`. The root anchor keeps it clear of
  `src/claude_code_hooks_daemon/plugins/`, the legacy loader's Python package.
- `plugins install` also writes `/plugins/` to the clone's `.git/info/exclude`. A `.gitignore` entry exists only at
  tags that carry it. Without the second rule, a rollback or downgrade to an older tag would make `plugins/`
  untracked, and the next unattended upgrade would refuse the dirty clone.

With both in place, the upgrade path leaves the directory alone:

- `status --porcelain --untracked-files=normal` does not list ignored files, so the unattended clean-tree check
  (`scripts/upgrade.sh:1116-1123`) passes.
- `reset --hard` (`:1631`) leaves ignored files alone.
- Self-install upgrades use `checkout`, not `reset` (`:1627-1629`), and refuse unattended mode (`:1183-1184`).

Task 2.9 adds an upgrade test for both modes and for the rollback case.

## 5. Config precedence and loading

- Config precedence is built-in defaults, then the plugin's `config_schema.py` defaults, then
  `plugins.require.<name>.options` and `.handlers`. The project's `hooks-daemon.yaml` has the last word.
- The lock is read once, at daemon start, by the plugin loader, right after the single `Config` load and outside it. A
  missing or malformed lock degrades plugins (§8) and never fails the `Config` load (R5). The loader adds the lock's
  hash to the config fingerprint, so a lock edit without a restart shows as stale. This is new work, Task 2.9. Today
  the fingerprint covers only the `Config` model dump.
- Each plugin directory is added to the source fingerprint, so an edited vendor clone shows as stale. That is new work
  too (Task 2.9).
- Plugin handlers are registered through a per-handler config pass taken out of `register_all`. Today that pass walks
  only the built-in directory and derives config keys from `HandlerID` constants (`src/handlers/registry.py:690-697`,
  `:1082-1109`), so this is a refactor (Task 2.7). It gives plugin handlers options, `enabled`, priority, scope, tags,
  and injection of `_team_seat`, `_branches` and the rest. Namespaced names (`<plugin>:<handler>`) must pass through
  `depends_on`, `shares_options_with`, CLI arguments and config-key derivation.

## 6. Seat-scoped activation

**One daemon serves every session in a project, and the seat belongs to the session.** The payload carries
`TEAMCHAT_RUNTIME` (`src/constants/protocol.py:61-68`). Activation is therefore judged per event, from the cached
`SeatContextResolver`. No config is read for it.

**Activation is a coarse, per-session pre-filter, not the gate.** The manifest says:

```yaml
activation:
  team_role: coordinator     # true when the seat is a coordinator in ANY team it holds
  team_duty: host            # or: true when ANY held team gives the seat this duty
  subagents: exclude         # exclude (the default) or include
```

It follows the existing "any held team" helpers: `coordinator_advisory_armed` for the role and `duty_gate` for the
duty (`src/utils/team_role_gate.py:105-153`). It does not use the per-action `role_gate`, which needs the team the
action concerns and returns ROLE_UNKNOWN on the main thread without one (`:94-95`).

**A new helper is needed (Task 2.8).** `coordinator_advisory_armed` hard-codes the coordinator role and has no
sub-agent option (`:137-152`). A generic `any_team_role_armed(role, include_subagents)` is built on the same pattern,
and `coordinator_advisory_armed` becomes a call to it.

The same table applies to advisory and guard plugins. `kind` changes only the load-failure choice (§8):

| Seat state                                                                                                                   | Plugin                                                               |
| ---------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------- |
| No team (ABSENT), including a probe that gave no answer for a session never confirmed (`src/utils/teamchat_seat.py:822-844`) | inactive                                                             |
| RESOLVED, and the role or duty is declared in some held team                                                                 | active                                                               |
| RESOLVED, and no held team declares it                                                                                       | inactive                                                             |
| RESOLVED with an unreadable role in a held team                                                                              | active (as `coordinator_advisory_armed` arms today)                  |
| RESOLVED with an undeclared or unreadable duty                                                                               | inactive (duty is optional, owner ruling D1; `duty_gate` `:128-130`) |
| UNRESOLVED (a session already confirmed whose probe now fails)                                                               | active                                                               |
| Sub-agent, `subagents: exclude` (the default)                                                                                | inactive                                                             |
| Sub-agent, `subagents: include`                                                                                              | judged on a declared role or duty only, as `duty_gate` does          |

**Each handler keeps its own per-action gate as the authority.** The handlers that would move already gate themselves
(`src/handlers/session_start/coordinator_conduct.py:90`). The pre-filter only spares an inactive seat the cost of
running them.

**Guidance.** Team-scoped guidance reuses the existing `TeamOnlyGuidance` (`src/utils/teamchat_seat.py:919`): it is in
the project-wide block, shown only where teams are declared. Situational per-seat guidance comes from SessionStart
handlers, as `coordinator_conduct` does. Either way the plugin's rule IDs still reach `explain-rule` and the
hot-rules and enforced lists.

**One selector, not two.** Plan 00515 proposes per-host handler overlays, which would be a second selector beside this
one. The design proposes that `activation` grow a `host:` key instead. Task 2.4 asks for a ruling.

## 7. Daemon version compatibility (R4, R5)

| Running daemon                         | What happens                                                                                                                                                                    |
| -------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| older than `daemon.min_version`        | The plugin is not loaded. Health is degraded, and the SessionStart alert names the plugin and both versions. The fix: upgrade the daemon, or pin an older plugin release.       |
| between the minimum and `tested_up_to` | Loaded, silently.                                                                                                                                                               |
| newer than `tested_up_to`              | Loaded. `plugins status` and a once-per-session SessionStart note say: "plugin X was tested up to 3.85.0, running 3.90.1; if its handlers misbehave, suspect the plugin first". |
| no `tested_up_to`                      | Loaded, with the same note.                                                                                                                                                     |

**Nothing blocks a daemon upgrade (R5):**

- `scripts/upgrade.sh` never consults plugin manifests to refuse.
- No upgrade step treats a plugin as a failure, attended or unattended:
  - Step 15 (the daemon starts) cannot fail on a plugin, because no plugin problem fails the `Config` load or the
    start (§4, §5, §8).
  - Step 16.5 rolls back an unattended upgrade when project handlers fail validation (`scripts/upgrade_version.sh:1913-1939`).
    It never validates plugins, and Task 2.9 adds no parallel check. This is a deliberate difference from project
    handlers: a project handler is the project's own code, while a plugin's breakage is the plugin's to fix (R5).
  - Task 2.9 adds a test: an upgrade that breaks a plugin's import completes, in both modes, and the plugin shows as
    degraded.
- After the upgrade, the post-upgrade step runs `plugins status` and reports each plugin's compatibility. It is
  information, never a gate.
- If an upgrade removes something a plugin imports from outside the plugin API, that plugin fails to load (§8). The
  daemon and every other handler carry on.

## 8. Failure isolation

**No plugin failure stops the daemon (R5).** That covers a bad manifest, an import error, a daemon below `min_version`,
a missing or malformed lock, a lock mismatch, a dirty vendor clone, a clone that is missing on a fresh machine, and
options that fail the plugin's schema.

| Failure                                                        | Behaviour                                                                                                                                                                                                                                                                                                                                                                                                                               |
| -------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Any plugin fails to load, `on_load_failure: degrade` (default) | It is skipped and recorded like a broken project handler: health is degraded, with a SessionStart alert naming the plugin, the reason and the fix (`src/daemon/controller.py:947-979` is the model).                                                                                                                                                                                                                                    |
| A `guard` plugin fails to load, `on_load_failure: deny`        | The loader registers a PreToolUse stand-in limited to the manifest's `guards_tools`. It denies those tools with the reason "guard plugin X failed to load: <cause>; run `hooks-daemon plugins install` or remove it". So that the fix stays reachable, it never denies a `hooks-daemon` CLI command or an edit of `.claude/hooks-daemon.yaml` or the plugins lock. Only that plugin's scope fails closed; every built-in keeps running. |
| A handler raises during dispatch                               | The chain's existing handling (`src/core/chain.py:647-685`): fail open by default, fail closed in strict mode, always deny for a SAFETY+BLOCKING handler. Logs and health name the plugin.                                                                                                                                                                                                                                              |
| A handler is repeatedly slow                                   | Counted per plugin in health. Nothing is disabled automatically, because silently disabling a guard is the failure Plan 00482 forbids.                                                                                                                                                                                                                                                                                                  |

**What Plan 00482 asks** is that a crash must not *silently* turn a guard off. A loud degraded alert meets that. The
`deny` stand-in is there for a project that wants the guard's scope closed instead.

**Legacy plugin entries keep Plan 00063's fail-fast,** so no existing install changes behaviour.

## 9. Precedence between built-in, plugin and project handlers

**Run order stays priority-based** (`src/core/chain.py:71-76`). An origin tier would make a plugin's guard wait behind
every built-in advisory, which is not what a guard author means.

**A plugin can never relax a built-in's verdict (new work, Task 2.7).** Today the chain behaves like this:

- A terminal DENY, ASK or DEFER ends the chain (`src/core/chain.py:1170-1177`). On PermissionRequest a terminal ALLOW
  ends it too (`src/core/router.py:24`).
- The chain also keeps the **first** restrictive result, not the strictest. `final_result` is replaced only when the
  held result is not restrictive (`:1163-1164`), and `decided_by` follows the first restrictive handler (`:1160-1161`).
  The timeout path keeps the first result the same way (`:916-922`).

Because a plugin picks its own priority, a plugin ASK at priority 1 would beat a later built-in DENY on both counts.
Making it non-terminal alone does not help: the chain runs on, but the ASK is still the result kept. So the clamp
covers both which handlers run and which result wins.

1. **Nothing a plugin returns ends the chain.** Every plugin-origin result is non-terminal, DENY included, so every
   built-in still runs, side-effect handlers and recorders among them (`commit_side_effects`, `:1350`).
2. **A plugin-held result yields to a stricter one.** While the held `final_result` is plugin-origin, a later result
   replaces it if it is stricter (DENY over ASK over DEFER), and `decided_by` follows. This applies in both the
   main loop and the timeout path. Built-in results keep today's first-restrictive rule, so built-in behaviour does
   not change.
3. **A plugin cannot approve.** On PermissionRequest, a plugin ALLOW counts as no decision, so a plugin can never
   auto-approve a permission request.

Task 2.7's tests include a plugin ASK at priority 1 followed by a built-in DENY (the DENY must win and be named
`decided_by`), the same case through the timeout path, and a plugin ALLOW on PermissionRequest (no approval).

**Names cannot collide.** Plugin handler names are `<plugin>:<handler>`. Rule-ID prefixes are unique (§3).

**Config:** see §5. The project can disable any plugin handler.

**What a plugin cannot do through the daemon's interfaces:** disable, replace or reconfigure a built-in handler; end a
chain; have its result beat a stricter later one; approve a permission request; or claim another plugin's names or rule
IDs. **These limits bind well-behaved code
only.** A plugin runs in the daemon's Python process and could monkeypatch any of it (§11).

That gives the order the owner described: the daemon sets the floor, plugins add shared behaviour, and the project
decides.

## 10. Hot-path cost (R7)

- Manifests, option schemas and the lock are read once, at daemon start, by the plugin loader.
- Per event, the only added work is:
  - the seat pre-filter, only on events whose chain holds a seat-scoped plugin handler. On a cache hit this is one
    lookup on the cached `SeatContextResolver`. On a miss, once every `resolve_ttl_seconds`, `resolve()` runs the
    `teamchat whoami` subprocess (`src/utils/teamchat_seat.py:793-808`). Seat-gated built-ins already pay that cost
    today, but the Task 2.11 budget line counts it;
  - each active handler's own `matches()`.
- Plugin handlers get their config by injection (§5), so the plugin guidance tells them not to call
  `load_config_cached` per event. `plugins install` flags any plugin that does.
- Task 2.11 adds a line to the Plan 00652 hot-path budget (`CLAUDE/Performance/hot-path-budget.json`). It measures
  dispatch with the teamchat plugin loaded, compared with today's built-in handlers.

## 11. Security

**The threat, stated plainly.** A plugin is Python running inside the daemon process on every event, with the daemon's
rights. It sees every tool input, which can include file contents, commands and secrets typed into them. It can:

- read any file the daemon user can, including files `secret_file_guard` protects, because that guard judges tool calls,
  not the daemon's own code;
- open network connections;
- monkeypatch the router or any built-in guard.

In-process Python is not a security boundary. Installing a plugin is trusting its author, exactly as installing the
daemon is.

**What the controls protect against:** an upstream repository changing under you, an unreviewed update, a hijacked
source, an agent swapping a pin, and a broken plugin taking the daemon down. **What they don't protect against:** a
malicious author whose release you reviewed and accepted. Only the out-of-process option below addresses that.

| Control                        | Mechanism                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| ------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Explicit subscription          | Only plugins named in `plugins.require` load: no discovery, no transitive plugins, no auto-install (Composer's `allow-plugins` lesson).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| Pinning                        | The lock records source URL, constraint, resolved tag or branch and commit SHA. The commit SHA already fixes the tree, so no separate tree hash is kept. At start the daemon checks that each clone's HEAD is the locked commit and that the clone is clean. A mismatch is a load failure (§8).                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| Review on update               | `update` is the only thing that moves a pin. It prints the commit log and diffstat between the old and new commits. The lock diff is committed and goes through the project's normal review.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| Never ad hoc, never unattended | Pins move only through `update`, never on an event or at start. Unattended plugin updates are refused while the daemon's own signed-tag check is unbuilt (#586), the same as unattended daemon upgrades today.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| Pin tampering by an agent      | An agent can run `plugins require` with any source, `plugins update`, or edit `plugins.require` and the lock directly. `write_protected_paths` cannot stop that: it is off by default and guards against mistakes, not against a process (`src/handlers/pre_tool_use/write_protected_paths.py:17-18`, `:802-804`). The control is **committed-only loading**: at start, the daemon loads a plugin only if its lock entry matches the lock in `HEAD`. An uncommitted pin degrades the plugin with the reason "uncommitted plugin pin". Every pin that runs is therefore in history before it runs, but an agent that may commit can still add one. Whether adding a plugin, or changing a source, also needs a cited human approval is Task 2.5. |
| Provenance                     | A changed `source` for a plugin already in the lock is a new trust decision: `update` refuses it without `--accept-source-change`. Optional `plugins.trust: signed` with `plugins.trusted_keys` requires a signed tag, verified with the #586 verifier the daemon will use for its own tags. It is built once and shared.                                                                                                                                                                                                                                                                                                                                                                                                                       |
| No install-time code           | A plugin has no install scripts and no Python dependencies in v1, so `install` is a git clone and checkout only. That removes npm-style `postinstall` and dependency-confusion attacks.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| Least config                   | A plugin receives only its own `options` and the injected context its handlers declare. The daemon never passes it another section's config.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| Chain clamps                   | A plugin never ends a chain, its result yields to any stricter later one, and it cannot approve a permission request (§9). So a well-behaved but buggy plugin cannot relax a built-in guard.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| Failure isolation              | §8. A broken plugin never stops the daemon or the built-in guards.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |

**Out-of-process execution: the one real isolation, offered as a later stage.** Third-party plugins could run in a
per-plugin subprocess that gets the event as JSON on a pipe, with a scrubbed environment and, on Linux, a read-only
filesystem view. That makes the threat bounded rather than trusted. It costs a process round-trip per event per active
plugin, which the hot-path budget has to absorb. This design keeps v1 in-process, matching how the daemon trusts project
handlers today. Task 2.5 asks the owner whether third-party plugins must wait for this stage.

## 12. Prior art

| System                                                      | What it does                                                                                                                                                                                                                                                                       | Take                                                                                                                                | Leave                                                                                                                                |
| ----------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------ |
| **PHP Composer** (the owner's model)                        | `composer.json` constraints (`^`, `~`, `dev-<branch>`); `composer.lock` pins an exact commit per package; `install` follows the lock, `update` re-resolves; a lock `content-hash` detects staleness; since 2.2, `allow-plugins` must list each package allowed to run plugin code. | The require/lock split, `install` versus `update`, branch tracking with a pinned commit, the staleness hash, and explicit allowing. | The dependency solver, Packagist, dist archives and scripts.                                                                         |
| **pre-commit**                                              | `.pre-commit-config.yaml` names `repo` plus `rev`. `autoupdate` moves each `rev` to the latest tag, and `--freeze` writes the SHA. Repositories are cloned into a per-user cache and it warns on a mutable `rev`.                                                                  | A git repository plus a ref as the whole unit; "latest tag" as the default; freezing to a SHA.                                      | Keeping the pin in the same file as the request; Composer's separate lock reviews better.                                            |
| **asdf plugins**                                            | Plugins are git repositories cloned into `~/.asdf/plugins`. `asdf plugin update` pulls the default branch unless given a ref, and there is no lock.                                                                                                                                | Nothing new.                                                                                                                        | Exactly the "ad hoc" updating the owner rules out: without a lock, two machines run different plugin code.                           |
| **Go modules**                                              | `go.mod` states minimum versions, and minimal version selection takes the maximum of the stated minimums. `go.sum` records hashes, checked against a public checksum database for provenance.                                                                                      | Hash-verifying what was fetched. A minimum version as the compatibility statement.                                                  | Version selection is only needed for plugin-to-plugin dependencies, which v1 leaves out. A public checksum database is out of scope. |
| **Terraform providers**                                     | `required_providers` constraints; `.terraform.lock.hcl` records the chosen version and hashes; providers are signed and verified at install.                                                                                                                                       | Verifying signatures at install, not on every run; a lock carrying hashes.                                                          | Per-platform builds.                                                                                                                 |
| **WordPress plugin headers** (and VS Code `engines.vscode`) | WordPress alone has the full pairing: "Requires at least" stops activation below that version, and "Tested up to" only warns when running past it. VS Code's `engines.vscode` is the minimum half on its own.                                                                      | The exact `min_version` and `tested_up_to` pairing of R4 and R5.                                                                    | Marketplace ranking.                                                                                                                 |
| **Claude Code plugin marketplaces** (Plan 00468)            | A marketplace is a git repository listing plugins and their sources. A user adds the marketplace, then installs and enables plugins per scope.                                                                                                                                     | A shared listing could later become a `plugins search`.                                                                             | A marketplace in v1; the owner asked for subscription, not discovery.                                                                |
| **The daemon itself**                                       | A git clone checked out at a release tag, upgraded by a script with a lock, a snapshot and a rollback.                                                                                                                                                                             | The formal process R1 asks for: `plugins update` is to plugins what `upgrade` is to the daemon.                                     | Nothing.                                                                                                                             |

## 13. The teamchat coordination plugin

**Relationship to Plan 00630.** Plan 00630 is the owner's order to build the coordinator behaviours into the daemon
core. Its design doesn't reject a plugin route; there wasn't one. The owner's new idea names teamchat as the model
plugin, so the move is the owner's new direction, and Task 2.1 confirms it. It should wait until 00630's open children
(00632, 00633, 00636) land, so nothing moves while it is being built.

**Protection stays built-in.** A plugin is opt-in, so a guard that moved into one would vanish silently from any project
that didn't subscribe. That is the same reasoning as the owner's "Not protection" rule for the hooks-daemon mod (Plan
00497). It applies to every seat guard, so the plugin carries advisories only:

| Handler                                    | Kind                                                                                                                                                                                                                                                                                | Proposal                                                                   |
| ------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------- |
| `coordinator_conduct`, `coordinator_board` | Coordinator advisories (SessionStart)                                                                                                                                                                                                                                               | Move                                                                       |
| `owner_directives_register`                | Coordinator advisory (UserPromptSubmit)                                                                                                                                                                                                                                             | Move                                                                       |
| `ci_state_reading`, `auto_continue_stop`   | General handlers with a coordinator branch                                                                                                                                                                                                                                          | The coordinator parts move into plugin handlers; the general handlers stay |
| `human_approval_check`                     | Coordinator safety guard                                                                                                                                                                                                                                                            | Built-in                                                                   |
| `owner_wait_stop_guard`                    | Coordinator stop guard that denies (`src/handlers/stop/owner_wait_stop_guard.py:295`, `:743-745`), and coupled to core (`auto_continue_stop.py:107-108`, `:844-853`; `utils/owner_wait_check.py`, `utils/owner_wait_bus.py`, `utils/stand_in_cron.py:227`, `utils/wind_down.py:23`) | Built-in                                                                   |
| `host_seat_lane_guard`                     | Duty `host` guard                                                                                                                                                                                                                                                                   | Built-in                                                                   |

So the teamchat plugin is an `advisory` plugin. The seat probe (`teamchat_seat.py`, `team_role_gate.py`) and
`TeamSeatConfig` stay in core and are exported through the plugin API.

**Where its repository lives** is the owner's call (Task 2.2). The options are a new
`hooks-daemon-plugin-teamchat` repository, or a directory in the teamchat kit's own repository, so the kit and its
daemon advice release together.

**Migration steps**, each a child plan, done test-first:

1. Build the loader, the plugin API and the `plugins` CLI (Tasks 3.1 to 3.4), with a fixture plugin repository.
2. Create the plugin repository and move `coordinator_conduct` first.
   - Its rule IDs move through `moved_rule_ids`.
   - Its old config key stays as an alias for one release.
   - A `config-changes` manifest records the move, so `upgrade` rewrites `handlers.session_start.coordinator_conduct`
     into `plugins.require.teamchat-coordination.handlers.coordinator_conduct`.
3. Move the rest of the advisories, and split out the coordinator parts of `ci_state_reading` and
   `auto_continue_stop`.
4. **Only if the owner rules for it (Task 2.3):** `init` and `upgrade` offer to add the plugin to `plugins.require`
   for projects with `team_seat.detection: auto`. Otherwise subscribing stays a manual step.

## 14. Review findings and where the design answers them

**The review of v1:**

| Finding                                                                                                         | Answer                                                                                        |
| --------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------- |
| B1: a plugin can relax a built-in deny through an early terminal ASK or DEFER, or an ALLOW on PermissionRequest | §9, completed by X1 below                                                                     |
| B2: the seat wrapper can't use the per-action `role_gate`                                                       | §6: activation is a per-session pre-filter on the any-held-team helpers, with the state table |
| S1: the threat model was unstated; the lock was agent-writable                                                  | §11 in full                                                                                   |
| S2: `rule_prefix` against kept rule IDs                                                                         | §3: `moved_rule_ids` backed by a core table; prefixes are unique                              |
| S3: `owner_wait_stop_guard` is protection too                                                                   | §13: kept built-in; the plugin is advisory only                                               |
| S4: the cache inside the clone breaks unattended upgrade                                                        | §4: a root-anchored, gitignored `/plugins/`, with an upgrade test                             |
| S5: the fingerprint claims were stated as fact                                                                  | §5: marked new work (Task 2.9)                                                                |
| S6: where first-party plugins live was ambiguous                                                                | Gone: every plugin is a repository in the vendor directory (R1, R3)                           |
| S7: config collisions under `extra="allow"`                                                                     | §4: `plugins.require.<name>` with `extra="forbid"`                                            |
| S8: no plugin API contract                                                                                      | §3: `plugin_api`, pinned by a test                                                            |
| S9: register-time plumbing was understated                                                                      | §5: a refactor, Task 2.7                                                                      |
| S10: fail-fast took down every guard                                                                            | §8: no plugin failure stops the daemon; a per-plugin `deny` stand-in instead                  |
| S11, fact-check: Plan 00625 Phase 9 is stale                                                                    | #586 throughout                                                                               |
| Fact-check: the `get_claude_md()` citation                                                                      | §2 cites `src/core/claude_md_injector.py`                                                     |
| N1: reuse `TeamOnlyGuidance`                                                                                    | §6                                                                                            |
| N2: explain-rule needs a package lookup                                                                         | Task 2.6 includes it                                                                          |
| N3: the Option B critique was uneven                                                                            | §15                                                                                           |
| N4: docs and assets coverage was thin                                                                           | §3: v1 scope stated                                                                           |
| N5: the default subscription reopened a decision                                                                | §13 step 4 is conditional on Task 2.3                                                         |

**The re-review of v2:**

| Finding                                                                                                          | Answer                                                                                                                                                     |
| ---------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------- |
| X1: the chain keeps the first restrictive result, so a non-terminal plugin ASK still beats a later built-in DENY | §9: plugin results never end a chain and yield to any stricter later result, in the loop and the timeout path, with tests                                  |
| S1: Step 16.5 would roll back an upgrade on a plugin failure                                                     | §7: no upgrade step validates plugins; a test proves an upgrade completes over a broken plugin                                                             |
| S2: plugin schema or lock failures inside the `Config` load could stop the daemon                                | §4, §5: options stay raw in `Config`; the loader validates them and reads the lock after the load; failures degrade one plugin                             |
| S3: the `deny` stand-in blocked its own fix                                                                      | §8: scoped to `guards_tools`; the `hooks-daemon` CLI, the daemon config and the lock are never denied                                                      |
| S4: a plugin ALLOW could still approve a permission request                                                      | §9: a plugin ALLOW on PermissionRequest counts as no decision                                                                                              |
| S5: `write_protected_paths` overstated                                                                           | §11: replaced by committed-only loading, stated honestly; the human step is Task 2.5                                                                       |
| S6: the seat table did not match the helpers                                                                     | §6: a new generic helper, a corrected table, one table for both kinds; §3 no longer claims `kind` changes activation; §10 counts the cache-miss subprocess |
| S7: the self-install vendor path was undefined                                                                   | §4: `$DAEMON_DIR/plugins/` in both modes, tested                                                                                                           |
| S8: a rollback to a pre-plugin tag made `plugins/` untracked                                                     | §4: `plugins install` also writes `.git/info/exclude`                                                                                                      |
| S9: no failure mode for `plugins install` inside install, upgrade and provision                                  | §4: a warning, never a failed step                                                                                                                         |
| N1: the tree hash duplicated the commit SHA                                                                      | §11: dropped                                                                                                                                               |
| N2: `require` without a constraint                                                                               | §4: writes `^<latest tag>`                                                                                                                                 |
| N3: prior-art refinements                                                                                        | §4 and §12: `allow-plugins` called an analogy; WordPress named as the full precedent                                                                       |
| N4: the Go selection wording                                                                                     | §12: "the maximum of the stated minimums"                                                                                                                  |

## 15. Options, ranked

**Option A (recommended): the Composer model, with vendor clones run in-process.** This is §3 to §13.

- **For:**
  - It is what the owner described.
  - Plugins upgrade through a formal process with a reviewed lock.
  - A plugin never blocks the daemon.
  - It reuses the existing `plugins:` section, project-handler isolation, the seat helpers and the #586 signature work.
- **Against:**
  - New code: the CLI, the lock, the vendor clones and the plugin API.
  - In-process code is trusted, not contained.

**Option B: Python distributions in the daemon's virtual environment,** found through entry points.

- **For:**
  - Standard versioning.
  - Pinning can match A's (`git+URL@sha` with `--require-hashes`).
  - Plugins could carry dependencies.
- **Against:**
  - Upgrade rebuilds the virtual environment (`scripts/upgrade_version.sh` Step 7), so every daemon upgrade must
    reinstall every plugin. That couples plugins to the upgrade the owner said they must never block.
  - A plugin's dependency pin can conflict with the daemon's own.
  - Isolation is otherwise the same as A: both share the interpreter.
  - It is far from the Composer model the owner asked for.

**Option C: vendored project handlers.** `plugins sync` copies a pinned repository's handler files into
`.claude/project-handlers/<plugin>/`.

- **For:** the smallest build, reusing project-handler discovery, isolation and tests.
- **Against:**
  - The files are copied into every subscribing repository, which is the bloat the owner wants to avoid.
  - Project handlers get no config pass, injection or namespace, so seat scope and options are hand-built in every
    handler.
  - A project can edit the copy and drift from upstream.

**Later stage for A: out-of-process third-party plugins** (§11). This is the only option that contains a malicious
plugin. Its cost is per-event latency.

**Ranking:** A, then C, then B. C is the fallback if something is wanted sooner. B is last because it ties plugins to
the daemon's virtual environment, and so to daemon upgrades.
