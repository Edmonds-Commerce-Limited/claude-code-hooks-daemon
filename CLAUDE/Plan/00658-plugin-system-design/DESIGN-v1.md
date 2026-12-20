# Plan 00658 design: daemon plugin packages

The design detail behind [PLAN.md](PLAN.md). Facts about today's code are cited `path:line`, with `src/` meaning
`src/claude_code_hooks_daemon/`. They come from a read-only survey of the tree at `origin/main`
([survey](subagent-reports/261211-plugin-machinery-survey-opus.md)), and the dedupe check is in
[subagent-reports/261211-hooks-daemon-plan-dedupe-scout.md](subagent-reports/261211-hooks-daemon-plan-dedupe-scout.md).

## 1. The owner's idea

Projects can subscribe to one or more first-party or third-party **plugins**. A plugin is a packaged set of handlers,
config and the rest. Plugins sit between the daemon's built-in handlers and a project's own handlers. The teamchat
coordination handlers are the model case: only some seats need them, but every seat of that kind needs the same ones. So
one central version beats both bloating the daemon and hand-syncing project handlers between repositories.

## 2. What exists today

The daemon already has a `plugins:` section and a loader. Both are thin, and they work for a single file, not for a
package.

| Area             | Today                                                                                                                                                                                                                                                                        | Gap for the idea                                                                                                                        |
| ---------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------- |
| Unit             | One `.py` file with one Handler class for one event (`src/plugins/loader.py:135-159`, `:323`)                                                                                                                                                                                | No package; no manifest; one event per entry                                                                                            |
| Config           | `PluginConfig{path, event_type, handlers, enabled}` (`src/config/models.py:570-623`); nothing reads `handlers`                                                                                                                                                               | No version, source, options or activation                                                                                               |
| Loading          | Once, at daemon start, after the built-ins (`src/daemon/controller.py:378-404`)                                                                                                                                                                                              | Already off the hot path: keep it that way                                                                                              |
| Load failure     | Raises `RuntimeError`, so the daemon refuses to start (`src/plugins/loader.py:337-344`, Plan 00063)                                                                                                                                                                          | Too strict for an optional plugin                                                                                                       |
| Handler config   | `apply_handler_config` and the injection of `_branches`, `_team_seat`, `_scratch` and the rest run only for built-ins (`src/handlers/registry.py:632-934`)                                                                                                                   | Plugin handlers get no options, priority, scope, tags or injection                                                                      |
| Names            | A duplicate name logs an error and both handlers stay registered; plugins are not name-checked (`src/core/chain.py:542-564`)                                                                                                                                                 | No namespace, so collisions are possible                                                                                                |
| Order            | One sort by (slow-sweep tag, priority, name), with no origin tier (`src/core/chain.py:71-76`)                                                                                                                                                                                | Fine: see §7                                                                                                                            |
| Rules and docs   | `explain-rule` and `explain-handler` load plugin handlers, and a plugin that fails contributes nothing (`src/rule_explain/lookup.py:116-224`, Plan 00589); the `<hooksdaemon>` block takes every registered handler's `get_claude_md()` (`src/daemon/controller.py:451-480`) | Works; needs a rule-ID prefix per plugin                                                                                                |
| Project handlers | Directory-discovered; a broken file is skipped and shown as degraded health (`src/handlers/project_loader.py:377-392`; `src/daemon/controller.py:947-979`); a built-in wins a name clash (`:906-917`)                                                                        | The isolation model plugins should copy                                                                                                 |
| Upgrade          | The daemon is a git clone checked out at a release tag (`scripts/upgrade.sh`); `daemon.expected_version` pins it; an exclusive upgrade lock exists                                                                                                                           | Unattended upgrade is refused until release-tag signatures are verified (`UNATTENDED_SIGNATURE_GATE_WIRED = False`, Plan 00625 Phase 9) |
| Seat detection   | `src/utils/teamchat_seat.py` asks `teamchat whoami --json`; `SeatContextResolver` caches the answer for `team_seat.resolve_ttl_seconds` (60 by default); `src/utils/team_role_gate.py` gives APPLIES, ROLE_UNKNOWN or NOT_APPLICABLE                                         | Already per event and cached: the activation hook                                                                                       |

**The word "plugin" already has two other meanings here.** The ccy supervisor has worker plugins (Plan 00487,
`--plugin NAME=WORKER.PY`), and Claude Code has marketplace plugins (Plan 00468, `CLAUDE/ClaudeCodePlugins.md`). This
design keeps the owner's word, extends the existing daemon `plugins:` section, and calls the unit a **plugin package**
wherever the bare word could be read as either of the others.

## 3. What a plugin package is

A plugin package is a directory with a manifest at its root:

```
teamchat-coordination/
  plugin.yaml             # the manifest
  handlers/
    pre_tool_use/human_approval_check.py
    session_start/coordinator_conduct.py
    ...
  config_schema.py        # optional pydantic model for the plugin's own options
  docs/                   # optional: agent-facing docs explain-handler can point at
  tests/                  # the package's own tests
```

The manifest (`plugin.yaml`) declares:

- **name**: a short slug. It namespaces everything the package adds: handler names become `<name>:<handler>`, and its
  config sits under `plugins.<name>.options`.
- **version**: a semantic version.
- **requires_daemon**: a version range, for example `>=3.82,<4`. A package outside its range is not loaded, and health
  says why.
- **rule_prefix**: the prefix every one of its rule IDs must carry, for example `R-TC-`. The loader refuses a handler
  whose `get_rules()` returns an ID without it. That keeps `explain-rule` unambiguous.
- **handlers**: optional. By default every handler file under `handlers/<event>/` is loaded, the same discovery project
  handlers use (`src/handlers/project_loader.py:326-410`). Listing them pins the set.
- **activation**: optional. When the package's handlers act at all (§6).
- **defaults**: the option defaults, validated by `config_schema.py` when present.
- **safety**: `advisory` or `guard`. `guard` means at least one handler can deny, which changes how a load failure is
  treated (§8).

Rules and CLAUDE.md guidance need no new surface. A plugin handler is a normal `Handler`, so its `get_rules()` and
`get_claude_md()` already reach `explain-rule` and the `<hooksdaemon>` block. One caveat: that block is shared by the
whole project, but a seat-scoped package's guidance is only for some seats. Section 6 covers this.

## 4. Distribution, pinning and updates

**First-party packages ship inside the daemon repository**, under `plugins/<name>/`. They are versioned with the
daemon, installed and upgraded with it, and need no trust decision. This matches the owner's earlier ruling on the
hooks-daemon mod (Plan 00497: "deployed by the daemon… its version always matches the daemon"). It also covers the
teamchat case completely.

**Third-party packages come from a git source, pinned in a lock file.**

- A subscription names a `source` (a git URL) and a `version` (a tag or a range).
- `hooks-daemon plugins sync` resolves the version to a commit, fetches it into
  `.claude/hooks-daemon/plugins-cache/<name>/<sha>/`, and records the result in `.claude/hooks-daemon-plugins.lock`:
  name, source, requested version, resolved tag, commit SHA and a tree hash.
- The daemon loads only what the lock names and verifies the tree hash at start. A cache that doesn't match the lock is
  not loaded, and health says why.
- `sync` never runs at daemon start or on an event. It runs from `install`, `upgrade` and the command itself, so a
  network fault can never break a hook.
- **Updates** are `hooks-daemon plugins update [<name>]`: re-resolve within the declared range, then rewrite the lock.
  The lock change is committed like any other change, so the update is reviewed.

**Trust and signing for third-party packages.**

- A third-party package is code that runs inside the daemon process with the daemon's rights.
- Default policy: `plugins.trust: pinned`. Only commits named in the committed lock load, so trust is the review of the
  lock diff.
- Stricter policy: `plugins.trust: signed`. The resolved tag must carry a signature from a key in
  `plugins.trusted_keys`.
- That is the same check Plan 00625 Phase 9 needs for the daemon's own release tags. **Build it once and use it for
  both.** Until it exists, `signed` refuses to load, which matches how `--unattended` refuses today.
- Unattended plugin updates follow the daemon's auto-upgrade gate and are refused while the signature gate is unwired.

## 5. How a project subscribes

Subscribing extends the existing `plugins:` section, keeping the single-file entries for compatibility:

```yaml
plugins:
  packages:
    - name: teamchat-coordination          # first party: no source
    - name: acme-php-guards                # third party
      source: https://github.com/acme/hooks-daemon-php-guards.git
      version: "^1.4"
      required: true                       # §8
  teamchat-coordination:
    options:
      ci_state_reading_window: 20
    handlers:
      coordinator_board: {enabled: false}  # per-handler override
  paths: []                                # existing
  plugins: []                              # existing single-file entries
```

- Per-handler overrides use the same shape as `handlers.<event>.<key>`, and they go through the same
  `apply_handler_config` and injection pass as built-ins (§9). That closes today's gap, where plugin handlers get none
  of it.
- The plugin's option defaults merge under the project's values. The result is validated once, when the config loads.

## 6. Seat-scoped activation

**Seat scope has to be judged per event, not at load time.** One daemon serves every session in a project, and the
seat belongs to the session. The payload carries `TEAMCHAT_RUNTIME` (`src/constants/protocol.py:61-68`), so a
coordinator session and a worker session in the same project share one daemon.

- The manifest's `activation` names a predicate, for example `team_role: coordinator`, or `team_duty: host`, or both
  with `any_team: true`.
- The router wraps each handler of a seat-scoped package in the existing `team_role_gate`. That gate already answers
  APPLIES, ROLE_UNKNOWN or NOT_APPLICABLE from the cached `SeatContextResolver`, so the check costs one dictionary
  lookup on a cache hit.
- For a `guard` package, ROLE_UNKNOWN means armed. A detected role can only add guards, never relax one: today's rule
  in `team_role_gate`, kept as is.
- **Guidance stays per seat.** A seat-scoped package should not add prose to the project-wide `<hooksdaemon>` block,
  which every seat loads. Its guidance goes out through SessionStart context, only to the sessions it activates for.
  `coordinator_conduct` already works this way. The loader enforces this: a seat-scoped package's `get_claude_md()`
  output is routed to SessionStart, not to the shared block.

**Seat scope and Plan 00515 overlap.** Plan 00515 (per-host handler overlays) would be a second selector beside seat
scope. One mechanism should own activation. This design proposes that `activation` grow a `host:` key rather than
00515 adding a separate overlay. That is for 00515's owner to rule on (Task 2.3).

## 7. Precedence between built-in, plugin and project handlers

There are two separate questions: what runs first, and whose config wins.

**What runs first:** priority alone, unchanged (`src/core/chain.py:71-76`). An origin tier would make a plugin's guard
run after every built-in advisory whatever its priority, which is not what a guard author means. Priorities stay
author-chosen, and a collision warns as it does today.

**Names cannot collide.** Plugin handler names are namespaced `<package>:<handler>`, so a plugin can never replace a
built-in or a project handler by name. Today a plugin with a built-in's name is registered twice
(`src/core/chain.py:542-564`); namespacing removes that case.

**Whose config wins:** built-in defaults, then plugin defaults, then project config. The project's
`hooks-daemon.yaml` has the last word on everything it is allowed to change.

**What a plugin cannot do:**

- disable, replace or reconfigure a built-in handler;
- relax a built-in guard's verdict, since chain semantics already let any deny win;
- inject into another package's namespace.

A project can turn off any plugin handler, the same way it turns off a built-in.

This order puts plugins between the two layers, as the owner described. The daemon supplies the floor, plugins add
shared behaviour, and the project decides.

## 8. Failure isolation

| Failure                                                                                 | Behaviour                                                                                                                                                                             |
| --------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| A package fails to load (bad manifest, import error, wrong daemon range, lock mismatch) | Skipped and recorded like a broken project handler: health is degraded, with a SessionStart alert naming the package and the reason (`src/daemon/controller.py:947-979` as the model) |
| The same, but the subscription says `required: true`, or the package is a `guard`       | The daemon refuses to start, keeping the Plan 00063 fail-fast rule for configured guards and Plan 00482's rule that a crash must not silently turn a safety guard off                 |
| A handler raises during dispatch                                                        | Today's chain handling (`src/core/chain.py:647-685`): fail open by default, fail closed in strict mode, always deny for a SAFETY+BLOCKING handler. Logs and health name the package   |
| A handler repeatedly exceeds its time budget                                            | Counted per package in health. No automatic disable, because disabling a guard silently is the failure 00482 forbids                                                                  |

The single-file `plugins.plugins` entries keep their current fail-fast behaviour, so nothing about an existing
install changes.

## 9. Hot-path cost (the owner's priority)

The rule is **no extra config loads per event**, and the design keeps it.

- Manifests, option defaults and the lock are read once, at daemon start, as part of the single `Config` load. The
  daemon's config fingerprint (Plan 00415) also covers the lock, so a lock edit without a restart shows as stale.
- Plugin handlers are registered through `register_all`'s config pass, so they get `_branches`, `_team_seat` and the
  rest by injection. They have no reason to call `load_config_cached` per event, and the package guidance says so.
- Per event, the only added work is the seat gate (one cache lookup) on seat-scoped handlers, plus each handler's own
  `matches()`.
- The package loader joins the hot-path budget of Plan 00652 (`CLAUDE/Performance/hot-path-budget.json`). Task 3.6
  adds a budget line measuring dispatch with the teamchat package loaded, compared with today's built-ins.

## 10. Migrating the teamchat coordination handlers as the first package

**Relationship to Plan 00630.** Plan 00630 is the owner's order to build these behaviours into the daemon core. Its
design does not reject a plugin route; there wasn't one. Moving them is the owner's new direction, so it needs the
owner's ruling (Task 2.1). It should wait until 00630's open children (00632, 00633, 00636) land, so nothing moves while
it is being built.

There are eight seat-gated handlers today. They split into three groups:

| Handler                                                                 | Kind                                                                          | Proposal                                                                                  |
| ----------------------------------------------------------------------- | ----------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------- |
| `coordinator_conduct`, `coordinator_board`, `owner_directives_register` | Coordinator-only advisories                                                   | Move into the package                                                                     |
| `owner_wait_stop_guard`                                                 | Coordinator-only stop guard                                                   | Move; the package is then a `guard` package                                               |
| `human_approval_check`                                                  | Coordinator safety guard (denies destructive acts without a cited human line) | **Keep built-in**, recommended: see below                                                 |
| `host_seat_lane_guard`                                                  | Duty `host` guard                                                             | **Keep built-in**, recommended: see below                                                 |
| `ci_state_reading`, `auto_continue_stop`                                | General handlers with a coordinator branch                                    | Keep built-in; move only the coordinator wind-down and advice parts into package handlers |

**Why keep the two safety guards built-in.** A plugin is opt-in. If `human_approval_check` moved, a project that hadn't
subscribed would lose a protection that today switches on for any coordinator seat. That is a silent weakening, which
the owner's earlier mod ruling forbids for a mod ("Not protection", Plan 00497). The seat probe (`teamchat_seat.py`,
`team_role_gate.py`) and `TeamSeatConfig` also stay in core, as the API packages build on.

The alternative is to move them too and make the package a default subscription for any project with
`team_seat.detection: auto`. That is cleaner packaging, but it rests on a default the owner has to accept (Task 2.2).

Migration steps, each its own child plan, done test-first:

1. Build the package loader (§3 to §9) with a fixture package.
2. Create `plugins/teamchat-coordination/` and move the first handler. The handler keeps its rule IDs; the old name
   stays as an alias for one release, so `explain-rule` and existing config keep working.
3. Move the rest. A `config-changes` manifest records the moved handler keys, so `upgrade` rewrites
   `handlers.<event>.<key>` entries to `plugins.teamchat-coordination.handlers.<key>`.
4. Make the package a default subscription for seats with `team_seat.detection: auto`. Leaving it out of the default
   is the owner's choice (Task 2.2).

## 11. Options, ranked

**Option A (recommended): manifest packages loaded by the daemon, first party in the repository, third party pinned
by a git lock.** This is §3 to §10.

- **For:** it builds on the existing `plugins:` section, loader and project-handler isolation; first-party packages need
  no trust story; one signature mechanism serves daemon and plugins; loading stays at start; seat scope uses the cached
  gate.
- **Against:** a new lock file and cache to maintain; `sync` is new code with a network path, kept out of hooks.

**Option B: Python distributions in the daemon's virtual environment**, found through entry points
(`pip install hooks-daemon-teamchat`).

- **For:** standard versioning and dependency resolution; plugins can have their own dependencies.
- **Against:**
  - Third-party code and its dependencies share the daemon's environment, so a plugin's pin can break the daemon.
  - `upgrade` rebuilds the virtual environment, so every upgrade must reinstall plugins.
  - Entry-point scanning adds start-up cost.
  - Trust falls to the package index, which the project's own guards already distrust
    (`R-PIP-NON-PYPI-INDEX`).
  - Nothing in seat scope or precedence gets easier.

**Option C: vendored project handlers.** `hooks-daemon plugins sync` copies a pinned source's handler files into
`.claude/project-handlers/<package>/` and records the lock.

- **For:** the smallest build. It reuses project handlers' discovery, isolation and test runner unchanged.
- **Against:**
  - The files are copied into every subscribing repository, which is the bloat and syncing the owner wants to avoid,
    now automated but still present.
  - Project handlers get no config pass, no injection and no namespace, so seat scope and options would have to be
    hand-built in every handler.
  - A project can edit the vendored copy and drift from upstream.

**Ranking:** A, then C, then B. C is the fallback if the owner wants something sooner: it fixes the hand-syncing but not
the config or precedence gaps. B is ranked last because the shared virtual environment is the opposite of the failure
isolation the owner asked for.
