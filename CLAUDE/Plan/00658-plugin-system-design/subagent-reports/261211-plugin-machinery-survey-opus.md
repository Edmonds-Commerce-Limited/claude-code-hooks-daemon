I found the plugin system already exists but is thin. A plugin is one `.py` file holding one Handler class, tied to one event. Loading happens once at daemon start and is fail-fast: a configured plugin that won't load stops the daemon. Plugin and project handlers bypass the per-handler config path entirely. All paths below are under `/workspace/src/claude_code_hooks_daemon/` unless they start with `/workspace/`.

## 1. The `plugins:` config section (`config/models.py`)
- **`PluginsConfig`** (`:626-640`, `extra="allow"`) has two fields:
  - `paths: list[str] = []`: search paths. These may sit outside the repo and may use a `{REPO_ROOT}` token.
  - `plugins: list[PluginConfig] = []`.
- **`PluginConfig`** (`:570-623`, `extra="allow"`) has four fields:
  - `path: str`: required, no default. It may be outside the repo (Plan 00303), and a `{REPO_ROOT}` token (Plan 00302) is allowed only in the leading position (validator `:614-623`).
  - `event_type: EventKey`: required. The validator at `:603-612` only accepts events the daemon actually dispatches (Plan 00362 D9).
  - `handlers: list[str] | None = None`: documented as "handler classes to load", but **nothing reads it**. The loader always loads exactly one module per entry (`plugins/loader.py:323`).
  - `enabled: bool = True`.
- The section hangs off the root model at `Config.plugins` (`config/models.py:4029`).
- **Cited issues:**
  - #17: Plan 00024 "plugin-system-fix" (`/workspace/CLAUDE/Plan/Completed/00024-plugin-system-fix/PLAN.md:8`).
  - #44: Plan 00426. The shipped `plugins:` examples didn't validate because none had the required `event_type` (`/workspace/CLAUDE/Plan/Completed/README.md:279`).
  - #171: Plan 00589 (`rule_explain/lookup.py:204`, `/workspace/CLAUDE/Plan/Completed/README.md:41`).

## 2. Plugin loader (`plugins/loader.py`)
- **What a plugin is:** a single `.py` file, imported by file path with `importlib.util.spec_from_file_location`, not as a package or module path.
- **Module name:** `_cchd_plugin_<name>_<hash(path)>`, so two plugins with the same filename can't collide and a plugin can't shadow a stdlib module (`:28`, `:35-47`, `:103-119`).
- **Finding the file** (`:274-321`):
  - If `path` is absolute and exists, or ends in `.py`, it is used directly.
  - Otherwise `path` is treated as a module name and looked up in `plugins.paths`.
  - Relative paths resolve against the workspace root.
- **Finding the class:** the file stem converted to PascalCase, trying the `Handler` suffix first. It must be a `Handler` subclass and is built with no arguments (`:135-159`).
- **No acceptance tests:** only a warning (`:174-194`).
- **When a plugin fails to load:**
  - Any import or instantiate failure is logged with an enhanced error (`utils/error_formatter.format_plugin_load_error`).
  - `load_from_plugins_config` then **raises `RuntimeError`**, which stops daemon start (`:337-344`).
  - The older `load_handlers_from_config` (deprecated, dict-based) only warns (`:352-407`).
- **Registration** (`daemon/controller.py:759-848`):
  - The loaded class name is matched back to a config entry by name. No match raises `RuntimeError` (`:815-824`), and so does a bad event (`:826-835`).
  - The handler then goes onto the router with `router.register(event_type, handler)` (`:838`).
- **When loading happens:** once, in `DaemonController.initialise`, after the built-ins (`controller.py:378-404`). `initialise` refuses to run twice (`:340-342`). There is **no reload during a run and nothing per event**.
- **A handler that raises during dispatch** gets the same chain handling as built-ins (`core/chain.py:647-685`):
  - fail-open by default;
  - fail-closed if `daemon.strict_mode` is set;
  - always denies if the handler is tagged SAFETY+BLOCKING.
- **There is no plugin-specific runtime isolation.**

## 3. Project handlers (`.claude/project-handlers/`)
- **Config:** `ProjectHandlersConfig` (`config/models.py:668-709`, `extra="forbid"`) has `enabled=True` and `path=".claude/project-handlers"` (absolute paths and the `{REPO_ROOT}` token allowed).
- **Discovery** (`handlers/project_loader.py:326-410`):
  - Looks only in the event-named subdirectories (`EVENT_TYPE_MAPPING`, e.g. `pre_tool_use/`).
  - Files are sorted; any starting with `_` or `test_` are skipped.
- **Loading** (`project_loader.py:154-303`):
  - Each file must contain exactly one concrete Handler subclass. More than one is an error.
  - If the class is abstract because an upgrade added an abstract method, the error names the missing methods and the version that added them (`:212-252`).
  - A `None` priority becomes `Priority.DEFAULT` (`:270-278`).
- **Failures are isolated, unlike plugins:**
  - A broken file is skipped and recorded as a `ProjectHandlerLoadFailure` (`:377-392`).
  - Failures are saved by `_persist_project_handler_health` (`controller.py:947-979`), which feeds the SessionStart alert.
  - They also show as the `project_handlers` degraded reason in `get_health` (`controller.py:1582-1583`, `1621-1624`).
- **Registration** (`controller.py:850-945`):
  - Runs after the plugins.
  - A name already on that event's chain means the **built-in (or earlier plugin) wins** and the project handler is skipped with a warning (`:906-917`).
  - A priority collision only warns; the handler still registers (`:919-928`).
- **Related fingerprint:** at startup the daemon also hashes the project-handlers directory (`controller.py:432-434`, Plan 00371).
- **CLI commands:** `init-project-handlers`, `validate-project-handlers` and `test-project-handlers` (`daemon/cli.py:21-23`).
  - `cmd_test_project_handlers` (`cli.py:10001`) runs pytest with `--import-mode=importlib` on the directory.
  - pytest is a dev-only extra, so the command checks for it first (`cli.py:262`, `:10046`).
  - It blocks the full-QA-gate pytest plugin for that run (`cli.py:270`).

## 4. Registry, ordering and overrides
- **Run order:** `handler_sort_key` sorts by (has the SLOW_SWEEP tag, priority, name) (`core/chain.py:71-76`). Lower priority number runs first.
- **There is no origin tier:** built-in, plugin and project handlers are all sorted together by priority.
- **Duplicate names:** `HandlerChain.add` logs an ERROR once per name but **still adds both** (`core/chain.py:542-564`).
  - Plugins have no pre-check, so a plugin with a built-in's name ends up registered twice.
  - Project handlers do have the skip-on-name check described in §3.
- **There is no way for a plugin or project handler to override, replace or disable a built-in.** No code does that.
- **The `handlers:` config section only reaches built-ins** (`handlers/registry.py:632-1030`). For plugin and project handlers:
  - `enabled`, `priority`, `scope` and options from `handlers.<event>.<key>` are **not applied**, because `apply_handler_config` is called only at `registry.py:843`, plus some CLI and one-off sites.
  - `enable_tags`/`disable_tags` are **not applied** either.
  - Plugins have only `PluginConfig.enabled`; project handlers have only the master switch.

## 5. Rules and the CLAUDE.md block
- **`explain-rule` / `explain-handler`** (Plan 00589, #171):
  - They call `discover_handler_rules(include_project_handlers=True)` (`rule_explain/lookup.py:116-156`), which adds `_project_handler_classes()` (`:159-195`) and `_plugin_handler_classes()` (`:197-224`).
  - The plugin side reuses `PluginLoader.load_from_plugins_config`. If it raises, the error is logged and plugins contribute no rules.
  - `collect_handler_rules` builds each class and calls `get_rules()`/`get_claude_md()`, skipping any class that raises (`:73-113`).
- **Default `include_project_handlers=False`**, so the block-report rule-ID index is built from built-ins only (`:130-138`).
- **The `<hooksdaemon>` block:** the controller gathers every handler on every router chain, plus pseudo-event handlers (`controller.py:451-453`), and passes them to `ClaudeMdInjector` (`:461-480`). Plugin and project handlers that return `get_claude_md()` are therefore included.
- **Related points:**
  - The injector comment saying only plugin and project handlers can be documented ahead of their code: `core/claude_md_injector.py:48-51`.
  - The base methods: `core/handler.py:284` (`get_claude_md`) and `:358` (`get_rules`).

## 6. Handler config
- **Options come in two passes in `register_all`:**
  - Pass 1 collects options with `handler_options()`. The class's own `validate_options(options)` returns `{key: problem}`, and any refused option is withheld while the handler runs on its default (`registry.py:379-395`, `:694-764`).
  - Option names that start with `_`, or would overwrite a method or read-only property, are refused (`:398-425`).
- **How options land:** each option is set as `self._<key>` (`:428-442`). `shares_options_with` merges a parent handler's options (`:834-843`).
- **Top-level config blocks are injected only into handlers that declare the attribute**, checked with `hasattr` (`registry.py:903-934`): `_reference_repos`, `_branches` (Plan 00558), `_scratch` (Plan 00627), `_team_seat` (Plan 00634), `_option_failures` and `_config_problems`.
- **This injection also happens only in `register_all`, so plugin and project handlers don't get it.**
- **Load timing:**
  - Daemon config is loaded once at start. A config fingerprint is recorded so an edit without a restart shows as stale (`controller.py:435`, Plan 00415).
  - `utils/config_cache.load_config_cached` (`:137`) is a cache that individual handlers call per event. It is keyed on the resolved path plus `(st_mtime_ns, st_size)` (`:124-134`). It caches parse/validation failures but never an `OSError`.
  - Callers include `owner_wait_stop_guard.py:382`, `auto_continue_stop.py:772`, `cron_stop_enforcer.py:155` and others.

## 7. Upgrade and auto-upgrade
- **How the daemon is installed:** as a git clone at `.claude/hooks-daemon`. `/workspace/scripts/upgrade.sh` (the first stage) fetches tags and checks out the target tag (`:1385`, `:1629`), or a tracked ref for branch installs (`:1636`). It then hands off to `/workspace/scripts/upgrade_version.sh` (the second stage).
- **Version pinning:**
  - `daemon.expected_version` in `.claude/hooks-daemon.yaml` is written by install and upgrade (`install/expected_version.py:1-17`, Plan 00477).
  - The venv carries a version stamp `vX.Y.Z` or `vX.Y.Z+<ref>.<sha>` (`install/install_stamp.py`, Plan 00291).
- **Upgrade lock:** a file created exclusively, holding an owner record, a heartbeat and generation-numbered takeover. It lives in the git common dir. The same block appears in `upgrade.sh` and `provision.sh` (`/workspace/scripts/upgrade.sh:224-260`).
  - Apart from this lock, the only lock file I found in the repo is `/workspace/uv.lock`, the Python dependency lock.
- **Auto-upgrade** (Plan 00625):
  - `install/auto_upgrade.py` only checks eligibility: no network, never starts anything (`:1-15`, `check_eligibility` `:298+`).
  - Failed attempts are recorded at `untracked/auto-upgrade/v<ver>.state`, plus a `halted` file.
  - Opt-in is the `daemon-auto-upgrade` standing authorisation (`handlers/user_prompt_submit/standing_authorisations.py:100`).
- **Signature/trust checks do not exist yet:**
  - `UNATTENDED_SIGNATURE_GATE_WIRED = False` (`standing_authorisations.py:107`; `upgrade.sh:61`).
  - So `--unattended` always refuses (`upgrade.sh:942-943`; `auto_upgrade.py:61-65`, `316-317`), pending "Plan 00625 Phase 9".
- **Upgrade CLI:** the daemon CLI has a `post-upgrade` subcommand (`cli.py:15318`). The upgrade itself is run by the shell scripts.

## 8. Teamchat seat handlers
- **Where seat identity comes from** (`utils/teamchat_seat.py`, Plan 00631, the only module that reads it):
  - It runs `$TEAMCHAT_KIT/bin/teamchat whoami --json`, giving `{"v":1,"teams":[{team,handle,role,duty}]}` (`:8-11`).
  - It uses the session's `TEAMCHAT_RUNTIME`/`TEAMCHAT_KIT`, stamped onto the hook payload by `init.sh` or taken from the connected process's environment (`constants/protocol.py:61-68`, `260-261`; `SessionSignals` `:186-213`).
- **Results are cached** by `SeatContextResolver` (`:746`) for `TeamSeatConfig.resolve_ttl_seconds` (60 by default).
- **States:** ABSENT, UNRESOLVED or RESOLVED.
- **Roles and duty:** roles are `coordinator | worker | probe`, per team. Duty is optional, and duty `host` overrides coordinator (`:30-38`).
- **The gates** (`utils/team_role_gate.py`):
  - `role_gate` (`:64`), `duty_gate` (`:105`), `coordinator_advisory_armed` (`:136`) and `probe_coordinator_advisory_armed` (`:156`).
  - Verdicts are APPLIES, ROLE_UNKNOWN (guards stay armed) or NOT_APPLICABLE.
  - Main thread only, unless the handler passes `include_subagents=True`.
  - A detected role can only add guards, never relax one.
- **Config:** `TeamSeatConfig` (`config/models.py:3929-3954`) has `detection: auto|off`, `resolve_ttl_seconds` (1 to 3600) and `teams_in_use` (controls guidance only).
- **Handlers that use the seat probe:**

| Handler | File | Plan | What it does |
|---|---|---|---|
| `host_seat_lane_guard` | `handlers/pre_tool_use/host_seat_lane_guard.py` | 00635 | Uses duty `host` in any team; blocks test, build, lint and QA |
| `human_approval_check` | `handlers/pre_tool_use/human_approval_check.py` | 00634 | Coordinator seat's destructive acts need a human; also judges sub-agents |
| `owner_wait_stop_guard` | `handlers/stop/owner_wait_stop_guard.py` | — | Coordinator per team |
| `coordinator_conduct` | `handlers/session_start/coordinator_conduct.py` | 00636 | Coordinator conduct notes |
| `coordinator_board` | `handlers/session_start/coordinator_board.py` | 00636 | Where a coordinator reads peers' state |
| `owner_directives_register` | `handlers/user_prompt_submit/owner_directives_register.py` | — | Replays owner directives to a coordinator seat |
| `ci_state_reading` | `handlers/post_tool_use/ci_state_reading.py` | — | Advice after CI-status commands on a coordinator seat |
| `auto_continue_stop` | `handlers/stop/auto_continue_stop.py` | — | Coordinator wind-down note; `_team_seat` at `:741` |

- **Not this probe:** `github_issue_assignment_guard.py` mentions an "admin seat", but that is repository admin, not the teamchat probe.

## 9. Other things named "plugin"
- **ccy supervisor plugins** (Plan 00487, `/workspace/CLAUDE/Plan/Completed/00487-supervisor-plugin-api-and-ccy-restart-plugin/PLAN.md:13-23`):
  - A plugin API for `.claude/ccy/claude-supervise.py`, which wraps the `claude` process.
  - Plugins are named explicitly with `--plugin NAME=WORKER.PY` / `--plugin-host` flags, never found by scanning a directory (`claude-supervise.py:107`, `:117`).
  - They control session lifecycle (restart at max age, `--run-for`). They are not hook handlers.
  - `.claude/ccy/plugins/` exists.
- **Claude Code plugins** (Plan 00468):
  - Plugins from Claude Code's own marketplace, enabled through `enabledPlugins` and recorded in `<config>/plugins/installed_plugins.json` (`utils/claude_plugins.py:1-25`).
  - Their hooks run as separate processes outside the daemon (`utils/plugin_hooks.py:1-10`).
  - The daemon only reports on them: `handlers/session_start/plugin_hooks_advisor.py`, `handlers/pre_tool_use/installed_plugin_edit_advisor.py`, `tool_report/plugin_costs.py`, and `CLAUDE/ClaudeCodePlugins.md`.
- **pytest plugin:** `qa.full_qa_gate` is also loaded as a pytest plugin (`cli.py:270`).
- **Not found:** no "plugin pack", plugin manifest, versioning, docs/rules bundle or subscription mechanism exists for daemon handler plugins.