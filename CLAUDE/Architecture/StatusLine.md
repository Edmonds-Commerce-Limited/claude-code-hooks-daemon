# Status Line System Architecture

**Last Updated**: July 2026

---

## Overview

The status line system provides a real-time information display in the Claude Code terminal, showing model name, context window usage, git branch, account identity, and daemon health metrics. It is implemented as a hook event type (`status_line`) processed by the daemon, so a render costs one warm socket round-trip instead of a cold Python start per update.

Claude Code calls the status line hook repeatedly during a session to refresh the terminal status bar, making it the highest-frequency surface (~0.3 renders/s observed). It is **not** free of process spawning: a render is measured at **62-66 ms, roughly 76% of it client-side spawn cost** (two `jq` spawns plus `python3` in the wrapper), with ~16 ms of git forks daemon-side. The daemon removes the per-render Python import, not the wrapper's spawns — the remaining headroom is in the wrapper. Figures from `CLAUDE/Plan/Completed/00154-daemon-performance-rust-vs-python-research/RESEARCH.md`.

---

## Architecture

### Data Flow

```
Claude Code
    |
    | Calls .claude/hooks/status-line (bash script)
    | Passes JSON via stdin: { model, context_window, workspace, ... }
    |
    v
.claude/hooks/status-line
    |
    | source .claude/init.sh (ensure daemon running)
    | jq: adds hook_event_name, wraps in {event: "Status", hook_input: ...}
    | Pipes JSON to daemon via Unix socket (send_request_stdin)
    |
    v
Daemon (Unix socket server)
    |
    | FrontController routes to EventType.STATUS_LINE
    | HandlerChain executes all matching handlers in priority order
    | All status line handlers are non-terminal (accumulate context)
    |
    v
HandlerChain returns ChainExecutionResult
    |
    | HookResult.to_json("Status") joins context[] with spaces
    | Returns: {"text": "username | Model | Ctx: 12.3% | main | hook-icon 5.2m 34MB | INFO"}
    |
    v
.claude/hooks/status-line
    |
    | jq: extracts .result.context, joins with space
    | Outputs plain text to stdout
    |
    v
Claude Code displays in terminal status bar
```

### Key Components

| Component        | Path                                                 | Role                                                       |
| ---------------- | ---------------------------------------------------- | ---------------------------------------------------------- |
| Hook script      | `.claude/hooks/status-line`                          | Entry point; forwards JSON to daemon, extracts text output |
| Init script      | `.claude/init.sh`                                    | Daemon lifecycle (ensure running, send via socket)         |
| Handler chain    | `src/claude_code_hooks_daemon/core/chain.py`         | Executes handlers in priority order, accumulates context   |
| HookResult       | `src/claude_code_hooks_daemon/core/hook_result.py`   | `to_json("Status")` joins context array into plain text    |
| Handler registry | `src/claude_code_hooks_daemon/handlers/registry.py`  | Maps `status_line` directory to `EventType.STATUS_LINE`    |
| Handlers         | `src/claude_code_hooks_daemon/handlers/status_line/` | Individual status line handlers                            |
| Configuration    | `.claude/hooks-daemon.yaml`                          | Enable/disable handlers, set priorities                    |
| Settings         | `.claude/settings.json`                              | Registers `statusLine.command` with Claude Code            |

---

## Handler Chain

All status line handlers are **non-terminal** (`terminal=False`). They all return `matches() = True` for every status event. Each handler contributes context fragments that are accumulated and joined with spaces.

### Handler Execution Order

| Priority | Handler                       | Config Key              | Output Example                                     | Data Source                                                          |
| -------- | ----------------------------- | ----------------------- | -------------------------------------------------- | -------------------------------------------------------------------- |
| 4        | `EnvironmentIndicatorHandler` | `environment_indicator` | `\| 💻 desktop` / `\| 🐳 docker` / `\| 📦 podman`  | `ProjectContext.container_runtime()` (cached at startup)             |
| 5        | `AccountDisplayHandler`       | `account_display`       | `username \|`                                      | `~/.claude/.last-launch.conf`                                        |
| 10       | `ModelContextHandler`         | `model_context`         | `Claude Opus 4.5 \| Ctx: [colored]12.3%[/colored]` | `hook_input.model`, `hook_input.context_window`, `hook_input.effort` |
| 20       | `GitBranchHandler`            | `git_branch`            | `\| main`                                          | `git branch --show-current` subprocess                               |
| 30       | `DaemonStatsHandler`          | `daemon_stats`          | `\| hook-icon 5.2m 34MB \| INFO`                   | `DaemonController.get_stats()`, `psutil`                             |
| 32       | `UpgradeNotifierHandler`      | `upgrade_notifier`      | `\| 📦 v3.41.0 → v3.42.0`                          | `version_check_cache.json` (written by `version_check` SessionStart) |

> The table lists the core informational elements. Additional status handlers exist (e.g. `git_repo_name`, `environment_indicator`, `current_time`, `supervisor_indicator`, `multithread_indicator`, `working_directory`, `startup_cleanup`, `context_sidecar`) — see `.claude/HOOKS-DAEMON.md` (regenerated by `generate-docs`) for the full, live-config list and their priorities.

### Handler Details

#### AccountDisplayHandler (Priority 5)

- **Purpose**: Shows the logged-in Claude account username
- **Data source**: Reads `~/.claude/.last-launch.conf`, extracts `LAST_TOKEN="..."` via regex
- **Output format**: `{username} |`
- **Failure mode**: Returns empty context (silent fail)

#### ModelContextHandler (Priority 10)

- **Purpose**: Shows model display name, effort-level signal bars, and colour-coded context window usage

- **Data source**: `hook_input["model"]["display_name"]` and `hook_input["context_window"]["used_percentage"]`

- **Output format**: `{model} {effort_bars} | {icon} 284K/1M 71% to compact`. Two figures: tokens held against the model's FULL window (`hook_input["context_window"]["total_input_tokens"]` over `context_window_size`), and the percentage of the way to the auto-compact window. Since Claude Code v2.1.336 `used_percentage` is `total_input_tokens` as a percentage of the auto-compact window, or of `context_window_size` when auto-compact is off (vendored `statusline.md`, `used_percentage`). The window is whatever Claude Code uses: the per-model `auto` setting (400K on current native-1M models, vendored `model-config.md`, "Compaction near 400K on a 1M model", where compaction runs at about 367K), or a size the user set with `/autocompact`, `--autocompact`, `autoCompactWindow` or `CLAUDE_CODE_AUTO_COMPACT_WINDOW`. The daemon does not assume a size. It recovers the denominator as `total_input_tokens * 100 / used_percentage`, allowing one point of rounding in `used_percentage`, and treats the percentage as compact-relative only when that denominator is certainly below `context_window_size` (`context_tiers.CompactWindowTracker.is_compact_relative`, the one decision point). A single reading near the full window is ambiguous and would toggle with rounding, so the tracker remembers, per session, the window sizes a clear reading allowed and keeps the decision while later readings overlap it; it holds at most 256 sessions and evicts the least recently used. Across a rising token count the decision changes at most once (full window to compact-relative). With floor rounding a window of about 990K of 1M may never read clearly and then stays on the full-window tier; with nearest rounding it switches once, at about 60%. A reading that no longer fits the remembered window (`/autocompact` changed it) is judged fresh, and ambiguous readings with no memory (auto-compact off, low usage) are never compact-relative. A compact-relative percentage is judged by the 200k tier (orange 51, red 76, critical 90, `compact_urgent` from 83), so `COMPACT NOW` and the ccy supervisor's `compact_urgent` fire shortly before Claude Code compacts, not at 60% of a 400K window. Otherwise, or when `total_input_tokens` is absent (older Claude Code), the plain `NN.N%` of the window shows, judged by the window-size tier as before. The sidecar applies the same rule and records `total_input_tokens`; `status_context_tokens` and the ccy supervisor's idle-compaction token floor use it instead of `used_percentage * window`, and `idle_compact_pct` is therefore a compact-relative percentage when the label reads "to compact". Implementation: `context_tiers.tier_window_size`.

- **Colour coding** (ANSI escape codes): the tier follows `classify_context` in `context_tiers.py`, keyed by window size (or the 200k tier when compact-relative). Green below half the orange threshold, yellow below orange, orange below red, red below critical, then critical (`🛑 COMPACT NOW`).

  | Tier                        | orange | red | critical | `compact_urgent` |
  | --------------------------- | ------ | --- | -------- | ---------------- |
  | 200k (and compact-relative) | 51     | 76  | 90       | 83               |
  | 1M window                   | 30     | 40  | 60       | 50               |

- **Failure mode**: Defaults to "Claude" model name, 0% usage

- **Effort level bars**: 5-segment bar (`▌▌▌▌▌`) over the tiers `low`/`medium`/`high`/`xhigh`/`max`, one active (orange) bar per tier position, remaining bars dim grey. Sourced primarily from the LIVE `hook_input["effort"]["level"]` field Claude Code sends on every status-line request — the level actually resolved for this session and model, and the only way to see a session-only level (`max`, or a level applied with `s` in the effort slider, neither of which Claude Code saves) or a pin (`/effort`, `--effort`, `CLAUDE_CODE_EFFORT_LEVEL`) that outranks the per-model level saved in settings.json. Falls back to `effortLevel` in settings.json (via the shared `settings_reader.read_claude_settings()`, mtime-cached) when the live field is absent, defaulting further to `"high"` (Claude Code's own default on most models) for Claude 4+ models when neither is set. An unrecognized effort string renders as the `"high"` tier's bar count rather than crashing.

#### EnvironmentIndicatorHandler (Priority 11)

- **Purpose**: Confirms at a glance whether the session runs at desktop (host) level or inside a container
- **Data source**: `ProjectContext.container_runtime()` — the container runtime is detected ONCE at daemon startup (honest OS-level markers only: `container` env var, `/.dockerenv`, `/run/.containerenv`, `/proc/1/cgroup`) and cached on the frozen `ProjectContext` singleton. The handler does NO per-render probing.
- **Output format**: `| 💻 desktop` (host) / `| 🐳 docker` / `| 📦 podman` / `| 📦 container` (generic runtime)
- **Honesty note**: detection NEVER counts the tautological `CLAUDECODE` / `CLAUDE_CODE_ENTRYPOINT` signals — those mean "running under Claude Code" (always true for this daemon), not "in a container"
- **Failure mode**: `container_runtime()` is `None` on a host → shows the desktop icon

#### GitBranchHandler (Priority 20)

- **Purpose**: Shows current git branch
- **Data source**: Runs `git rev-parse --show-toplevel` then `git branch --show-current` as subprocesses
- **Output format**: `| {branch_name}`
- **Working directory**: Uses `hook_input["workspace"]["current_dir"]` or `["project_dir"]`
- **Timeout**: `Timeout.GIT_STATUS_SHORT` (defined in constants)
- **Failure mode**: Returns empty context on non-git directories, subprocess errors, or timeouts

#### DaemonStatsHandler (Priority 30)

- **Purpose**: Shows daemon health metrics (developer diagnostics)
- **Default**: OFF (`get_default_enabled() -> False`, since v3.40.0). Enabled only in THIS dev repo as a documented exception.
- **Data source**: `DaemonController.get_stats()` for uptime/errors, `psutil.Process().memory_info()` for memory
- **Output format**: `| hook-icon {uptime}{memory} | {log_level}` and optionally `| error-icon {count} err`
- **Uptime formatting**: `<60s` = seconds, `<3600s` = minutes, `>=3600s` = hours
- **Memory**: Only shown if `psutil` package is available
- **Error count**: Only shown if `stats.errors > 0`
- **Note**: The `📦` upgrade arrow used to live here; it was extracted to `UpgradeNotifierHandler` (Plan 00167) so the on-by-default upgrade prompt no longer depends on this off-by-default health line.
- **Failure mode**: Returns empty context (silent fail)

#### UpgradeNotifierHandler (Priority 32)

- **Purpose**: Shows a daemon-upgrade-available prompt, independent of the developer health line
- **Default**: ON (`get_default_enabled() -> True`) — safe because it renders NOTHING unless an upgrade is genuinely available
- **Data source**: `version_check_cache.json` (in the daemon untracked dir), written by the `version_check` SessionStart handler
- **Output format**: `| 📦 v{current} → v{latest}` (or `| 📦 upgrade → v{latest}` when only the latest is known)
- **Staleness defence**: ignores a cache whose `current_version` differs from the running `__version__` (i.e. a cache written before an in-place upgrade)
- **Failure mode**: any error (missing/malformed cache, unexpected exception) → empty context (silent fail)

---

## Output Format

### How Context Fragments Become Text

1. Each handler returns `HookResult(context=[...])` with a list of string fragments
2. The `HandlerChain` accumulates all context lists from non-terminal handlers into a single list
3. `HookResult.to_json("Status")` **normalises** each fragment (strips its OUTER `|` and surrounding whitespace, preserving any INTERNAL `|`) and re-joins the surviving fragments with a single `|` separator (`_STATUS_JOIN`). Normalising both sides means a config-driven REORDER can never place two same-side segments adjacent and drop the `|` between them.
4. The result is `{"text": "joined string"}` (note: NOT the standard `hookSpecificOutput` format)
5. The bash hook script extracts `.result.context` (or `.text`) and prints it verbatim — including any embedded newlines from wrapping (below)

### Example Composed Output

```
jdoe | Claude Opus 4.5 | Ctx: [green]12.3%[/green] | main | hook-icon 5.2m 34MB | INFO
```

### Separator Convention

Handlers self-embed `|` (pipe with surrounding spaces) as the visual separator. A fragment may carry its `|` on either side (most lead with `| ...`; `AccountDisplayHandler` trails). Because `to_json` strips each fragment's outer separator and re-joins consistently, the side a handler picks no longer affects the boundary — only priority order does.

### Terminal-width-aware wrapping (Plan 00167)

When Claude Code forwards the real terminal width, the joined line wraps onto multiple rows at `|` segment boundaries so no segment ever runs off a narrow screen (Claude Code renders one terminal row per `\n`). The mechanics:

- **Width transport**: the daemon is a separate long-running process and does NOT inherit the client's `COLUMNS`/`LINES`. The jq-free transport in `init.sh` (`send_request_stdin`, Status branch) runs in the wrapper's own environment and forwards them into the Status payload as `terminal_columns` / `terminal_lines` (integers; omitted when unset or non-numeric so pre-v2.1.153 clients degrade cleanly). These are declared `["integer","null"]` in `STATUS_LINE_INPUT_SCHEMA` and survive on `HookInput` (`extra="allow"`).
- **Wrap**: `to_json` takes a `terminal_columns` argument (threaded from `controller.py`, `server.py`, and `front_controller.py`). When it is a positive int, `_wrap_status_parts` greedily first-fit-packs the normalised segments into rows no wider than the width, joined by `\n`; an oversize single segment gets its own row. The width used is `terminal_columns - STATUS_WRAP_MARGIN` (8, floor 1), not the full `COLUMNS`: Claude Code draws the status line inside its own spacing and the user's `padding`, and right-hand notifications share the row and "may truncate your status line output" (vendored `statusline.md`). A row packed to the full width was cut with an ellipsis and lost its tail, which is the context figure (N459). The margin is a conservative allowance — the docs give no figure. When width is absent/invalid, the single-line `|` join is used (backwards-compatible).
- **Display width**: `_display_width` measures each row by stripping ANSI escapes, counting East-Asian Wide/Fullwidth code points as 2 columns and combining/format characters (e.g. ZWJ, VS16) as 0. It is dependency-free and accurate to ±1 column — acceptable because wrapping only ever breaks at whole-segment boundaries, never mid-segment.

---

## Status Input Fields (used vs available)

Claude Code sends a JSON payload on every status-line call. The daemon accepts unknown keys (`additionalProperties: True`), so any field is reachable from a handler even before the schema names it.

**Currently READ by handlers**: `model.{id,display_name}`, `context_window.*`, `workspace.{current_dir,project_dir}`, `cost`, `effort.level`, `session_id`, `session_name`, `agent_type`, `rate_limits.{five_hour,seven_day}.{used_percentage,resets_at}` and `prompt_cache.*` (see below), plus the forwarded `terminal_columns` / `terminal_lines` (see wrapping, above).

**Documented but currently UNUSED** (available opportunistically): top-level `version`, `cwd`, `output_style`, `exceeds_200k_tokens`, `prompt_id`, `rate_limits.spend_limit`, and nested `agent.*`, `pr.*`, `worktree.*`, `vim.*`.

### `rate_limits` is READ: the usage snapshot and the usage segment

`rate_limits.five_hour` and `rate_limits.seven_day` (each `used_percentage`, 0 to 100 and possibly fractional, and `resets_at`, epoch seconds) arrive only for claude.ai Pro and Max sessions, only after the session's first response, and each window can be absent on its own. No other hook event carries usage, so the controller folds every Status event into one snapshot (`core/usage_snapshot.py`, held by the data layer):

- **One snapshot, not per session**: usage is account-wide. It lives in memory on `get_data_layer().usage` and is mirrored atomically to `{daemon_untracked_dir}/usage-snapshot.json` (written when the reading changes or every 60 s), so a restarted daemon still has the last reading. A failed write is logged and ignored.
- **An event without usage changes nothing**, and a payload carrying one window updates only that window.
- **A window past its `resets_at` reads as absent.** Expiry is applied when reading, against the caller's clock.
- **Accessor for other handlers**: `from claude_code_hooks_daemon.core.data_layer import latest_usage`; `latest_usage(now=None) -> UsageSnapshot | None`, a frozen dataclass with `five_hour` / `seven_day` (`UsageWindow(used_percentage, resets_at, observed_at)` or `None`), `highest_used_percentage()` and `UsageWindow.seconds_until_reset(now)`.
- **Segment**: `usage_indicator` (priority 16) renders `📈 5h10%|7d5%`: one background-coloured chip per window, using the `model_context` chip bands per window: green, yellow from `warn_pct` (60), orange from `high_pct` (80), red from `critical_pct` (90). A window below `warn_pct` is its label and percentage run together; from `warn_pct` it is spaced out and adds its reset countdown (`📈 5h 67% 3h 20m|7d5%`). The `|` between chips has no background. Percentages round down. Hidden when there is no live window. When the host's `hosts:` entry sets a usage ceiling (`session_ceiling`, resolved against the effective hostname), the segment ends with plain-text `⛔ 80%`: one figure when both windows share a limit, else each limited window labelled (`⛔ 5h 80% 7d 95%`). It is not shown without usage data, and a paused session also leads with `⏸ usage HH:MM`. `rate_limits` is therefore read by the data layer's usage snapshot (`core/usage_snapshot.py`), by `usage_indicator`, and by the usage-pause gates through `latest_usage()`. The upstream payload reference is the Claude Code status line docs, https://code.claude.com/docs/en/statusline; it is not vendored under `remote-docs/` because `remote-docs add` refuses the page (its example payload matches the `session-uuid` sensitive-content pattern).
- **Fixtures**: synthetic payloads in `tests/fixtures/status_usage/`, loaded by `tests/support/status_usage.py`. Whether a subagent (`agent`) payload carries `rate_limits` is not established; the snapshot reads it from any payload that does, and ignores one that does not.

### The session-mode segment (`session_mode_indicator`, Plan 00501)

`session_mode_indicator` (priority 18) renders `⚑ <top mode> +N`: the session's top mode by `ModeLabel` precedence (usage-paused > goal-blocked > awaiting-human > focus > unattended) and the count of the others, with the focus task (shortened to 32 characters) when focus leads. `utils.session_modes.displayed_policy` composes the badge from three sources, all cheap per render: the daemon's in-memory session-modes registry (focus, awaiting-human, goal-blocked; no file read), the session's usage-pause record through `MtimeCachedFile`, and the daemon's in-memory mode (`unattended`). It renders nothing with no mode.

- **An unreadable source is a named error, not an empty segment.** A registry failure renders a red `⚑ modes unreadable`; a pause record that exists but does not parse renders `⚑ usage-pause record unreadable`. Both are logged at WARNING. The bar itself never breaks.
- **History is not on the bar.** `hooks-daemon mode-history` prints every session's live modes and the recent transitions with their evidence.
- **The supervisor's WARNING is a different segment.** `supervisor: session-modes file unreadable -- ...` is the ccy supervisor's status message, not this segment; `explain_segment` names it and its fix. What the modes are and do: [SessionModes.md](../SessionModes.md).

### The running-subagents segment (`spend_meter`, issue #133)

`spend_meter` (priority 17) renders `⚙ 2 agents (opus, sonnet) · 140k` ONLY while sub-agents are running: the count, the model families (by count, then name) and the largest live context. It reads the live snapshot the Stop/SubagentStop sensors refresh, and shows nothing once that snapshot is older than 15 minutes or no agent runs.

- **No cumulative total on the bar.** The summed `tok-eq` figure was removed (it only grew and had no reference point). `hooks-daemon spend` and the ledger are unchanged.
- **Failures, in red, only when non-zero**: `2 unmeasured` is appended to the agents segment, or shown alone when no agent runs. It counts context-budget and resume-guard calls that failed open: a missing or unreadable transcript, a usage-less tail in a transcript that has usage, a handler error. A transcript with no assistant record yet is a start-up agent and is never counted (`transcript_tail.read_tail` returns None for it).

### `prompt_cache` is READ: the prompt-cache chips (Plan 00452)

Claude Code ships a pre-computed `prompt_cache` object on every Status payload (`warm`, `caching_observed`, `ttl`, `expires_at`, `hit_ratio`, `cache_write_tokens`, `last_miss_at`, `last_miss_cause`, `recache_tokens_if_cold`). Nothing is parsed from a transcript. `prompt_cache_tiers.classify_prompt_cache` decides the state (UNKNOWN, WARM, EXPIRING, COLD, plus a recent-miss flag) and `prompt_cache_indicator` (priority 15) renders it after a `⚡` icon as background-coloured chips, in the style of the usage segment:

- **Chips**: `main`, then `⑂` (sub-agents) and `Σ` (whole session, token-weighted rather than averaged), joined by an uncoloured `|`. `⑂` and `Σ` appear only once a sub-agent has run; the sub chip's TTL is the one the sub-agents actually wrote under (`5m`, `1h` or `5m+1h`). All healthy is `⚡ main|⑂|Σ`; a main-only session is `⚡ main`.
- **Colour by hit ratio, per chip**: green at or above `healthy_pct` (90), yellow from `warn_pct` (75), orange from `critical_pct` (50), red below it. A hit ratio is worse as it FALLS, the opposite direction from the usage thresholds. Colours are the `model_context` chip bands.
- **Detail only when not green**: `main 82% 1h`, `⑂ 62% 5m`, `Σ 70%`. Percentages round down, so 89.6% is never shown as the 90% green line.
- **Main-chip state overrides** (the worst of ratio and state wins; a state never makes a chip greener than its ratio): COLD is a red `❄ 509k` (rebuild tokens, or a bare `❄` when unknown); EXPIRING is at least yellow with `⏳4m` (`main 99% ⏳4m`); a recent miss is at least yellow with `↻ <cause>` (`main 99% ↻ messages_rewritten`, the cause omitted when absent).
- **Absence**: nothing is rendered while the state is UNKNOWN (no `prompt_cache`, or no caching observed yet), never a `0%`. A failing sub-agent sidecar read drops only the `⑂` and `Σ` chips.

> `COLUMNS` / `LINES` are NOT in this JSON — they are environment variables the `init.sh` transport forwards explicitly as `terminal_columns` / `terminal_lines`.

### Scheduled crons are not in the Status payload (feasible from disk)

A "⏰ N crons scheduled" indicator is a common request. The Status **input JSON carries no scheduled-cron information**, so it cannot be surfaced from the payload alone. It IS, however, **feasible from disk** and is documented here as a future enhancement rather than an impossibility:

- `~/.claude/jobs/<id>/state.json` records `inFlight.kinds: [session_cron]` and `selfWake: true` for backgrounded / self-waking jobs.
- `CronList` is the live per-session API for scheduled jobs.
- `~/.claude/jobs/<id>/pins.json` and per-session `~/.claude/tasks/` dirs also exist.

A status handler could read that on-disk store to render a cron indicator. Out of scope for Plan 00167 (see its Non-Goals); the enabling facts are captured here so the next attempt starts from "feasible", not "no data".

---

## Configuration

### Claude Code Settings (`settings.json`)

The status line hook is registered in `.claude/settings.json`:

```json
{
  "statusLine": {
    "type": "command",
    "command": "bash \"$CLAUDE_PROJECT_DIR\"/.claude/hooks/status-line",
    "refreshInterval": 1
  }
}
```

The `bash <path>` invocation is not cosmetic. Claude Code runs a `statusLine`
command through a shell exactly as it runs the event hooks, so invoking the
wrapper through `bash` makes its executable bit irrelevant — `bash` reads the
file as data and the kernel never checks `+x` (Plan 00102). A bare path
re-exposes the status line to every route that silently strips that bit.

### Daemon Configuration (`hooks-daemon.yaml`)

Each handler can be enabled/disabled and have its priority overridden:

```yaml
handlers:
  status_line:
    account_display:
      enabled: true
      priority: 5

    model_context:
      enabled: true
      priority: 10

    git_branch:
      enabled: true
      priority: 20

    daemon_stats:
      enabled: true
      priority: 30
```

### Disabling a Handler

Set `enabled: false` in `hooks-daemon.yaml`:

```yaml
handlers:
  status_line:
    daemon_stats:
      enabled: false
```

### Reordering Handlers

Change the `priority` value. Lower numbers execute first and appear earlier (leftmost) in the output:

```yaml
handlers:
  status_line:
    git_branch:
      priority: 8   # Move git branch before model context
```

### Naming the HOST machine (`host_hostname`, Plan 00411)

`environment_indicator` says what KIND of environment a session runs in
(desktop / docker / podman / lxc). `host_hostname` says WHICH machine — the
opt-in segment for people who work across several boxes.

**Inside podman or docker the host's name cannot be read.** A container has its
own UTS namespace, so `hostname`, `uname -n`, `/etc/hostname` and `$HOSTNAME`
all return the container ID. Probing a real one (rootless podman, Debian guest,
Fedora host) closed off every other route as well: no `/run/host`, no container
socket mounted, a zero-byte `/run/.containerenv`, and no reverse DNS for the
gateway. The segment therefore renders NOTHING rather than the container ID.

**So the mechanism is an explicit hand-off.** Whatever starts the container —
the ccy supervisor, a run script, a compose file — is the only thing that knows
the host's name, so it exports it. Two variables are read, in this order:

| variable                     | set by                                      |
| ---------------------------- | ------------------------------------------- |
| `CCY_HOST_HOSTNAME`          | the ccy supervisor                          |
| `HOOKS_DAEMON_HOST_HOSTNAME` | anything else — run script, compose, manual |

```bash
CCY_HOST_HOSTNAME="$(hostname)" podman run …
```

ccy's variable is checked first because in a ccy session it is the real answer;
the daemon's own is the route for setups without ccy. Both are equally
authoritative — each is an explicit hand-off from outside the namespace, which
is the only way the host's name can cross into a container.

**The value is treated as untrusted and validated against an allowlist.** It is
printed into a terminal once per second, so a name carrying an ANSI escape is
not cosmetic: `\033[` can reposition the cursor and repaint the line, and OSC
sequences can set the window title or reach the clipboard on some terminals. A
name is accepted only if it consists of `A-Z a-z 0-9 . _ -` and is at most 64
characters; anything else is refused outright, and refused values are never
written to a log (a log is read in a terminal too). Refusing rather than
stripping is deliberate — a name with the escape filtered out is no longer the
machine's name, and showing the remains would be a quieter version of the lie
the tilde marker exists to prevent. The same check applies to every rung,
including `/etc/hosts`, which inside a container is written by the runtime.

It must reach **the daemon's** environment, not an interactive shell's: the
daemon renders the status line, and resolves the name once at first render.
Note that `hooks-daemon status-line-explained` resolves in the CLI's OWN
process, so it can report "not resolved" while the daemon is rendering the name
perfectly well — check the real status line, not the explainer, when verifying.

Resolution is a ladder, first hit wins:

| rung | source                                                   | rendered as  |
| ---- | -------------------------------------------------------- | ------------ |
| 1    | `$CCY_HOST_HOSTNAME`, then `$HOOKS_DAEMON_HOST_HOSTNAME` | `@name`      |
| 2    | `gethostname()` — host or LXC ONLY                       | `@name`      |
| 3    | a `127.x` self-alias in `/etc/hosts`                     | `@~name`     |
| 4    | nothing resolvable                                       | (no segment) |

Rung 3 deliberately includes LXC: an LXC guest is normally a long-lived, named
machine, so its own hostname is the answer. Podman and Docker containers are
ephemeral and named by ID, so theirs is not.

**Rung 4 is a HINT, and the tilde says so.** Podman inherits the host's
`/etc/hosts`, so a host name genuinely can appear inside a container — but
whether that file NAMES the host depends on the host distribution: Debian and
Ubuntu write `127.0.1.1 <hostname>` at install, Fedora leaves it generic
because `systemd-hostnamed` owns the hostname. The same read succeeds on one
host and finds nothing on the next, and nothing inside the container can tell
which case it is in. A segment answering "which machine am I on?" is worse than
blank when it is confidently wrong, so an inferred name never looks like a read
one.

**Keep a real hostname out of a shared config.** `options.host_name` works
without any export, but `.claude/hooks-daemon.yaml` is usually committed — and
in a public repository that publishes an internal machine name. Prefer the
environment variable.

---

## Performance

### Why It Is Fast

1. **No process spawn**: After daemon warmup, all status updates go through an already-running Python process via Unix socket IPC. This avoids the ~200ms Python interpreter startup cost on every call.
2. **Non-terminal chain**: All handlers execute in a single pass through the chain. No early exits, no re-dispatching.
3. **Minimal I/O**: Most handlers read from in-memory state or fast local files. Only `GitBranchHandler` shells out to a subprocess.
4. **Silent failures**: Every handler catches exceptions and returns empty context rather than crashing the chain.

### The forwarder fast path (issue #131, Plan 00542)

The legacy forwarder path sources `.claude/init.sh` and starts `python3` on every tick (about 0.08 CPU-seconds). When `daemon.transport` enables the relay (`relay_enabled`) or nc (`nc_enabled`; the relay wins when both are on), the generated `.claude/hooks/status-line` first runs a bash-builtin-only block (`forwarder_generator.build_status_fast_path_block`) that:

1. computes the per-event socket path exactly as the relay guard does and requires it to be a socket;
2. reads stdin, requires a JSON object, and splices in `"hooks_daemon_raw_text":true` plus `terminal_columns` / `terminal_lines` from `COLUMNS` / `LINES` (digits only);
3. sends it through the enabled client with a 2 second timeout, requires the reply to start with the sentinel byte, strips it, and prints the rest.

The daemon (`HooksDaemon._answer_event`) answers a raw-text Status request with the sentinel (`RawTextReply.SENTINEL`, the ASCII record separator 0x1e) followed by the exact line the python rung prints: `text` plus a newline, `⚠️ ERROR: <msg>` for an error, `⚠️ NO STATUS DATA` for no text. The sentinel is what lets the client reject the JSON a daemon from before raw mode sends during an upgrade.

**No silent fallbacks.** The ONE hand-off to the legacy path (stdin replayed) is "no daemon answered": no socket file, or a refused connection (relay exit 10, nc exit 1). The legacy start-up path starts the daemon and reports loudly (`DAEMON FAILED`, venv building). A payload that is not a JSON object is handed off too. Every other fault prints one red line naming the fault and the fix, and exits 0, so the status line itself is the loud channel:

| Fault                                                         | Red line                                                                                              |
| ------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------- |
| relay enabled, binary missing or not executable               | `hooks-relay missing or not executable (<path>): run bin/hooks-daemon transport on`                   |
| nc enabled, probe says no unix sockets (or no probe recorded) | `nc cannot do unix sockets (HOOKS_DAEMON_NC_UNIX_CAPABLE=<0>): run bin/hooks-daemon transport status` |
| nc enabled, `nc` not on PATH                                  | `nc not found on PATH: ...`                                                                           |
| relay exit 11                                                 | `status timed out after 2s (daemon busy)`                                                             |
| any other client exit above 0 (relay 12, 13, ...; nc 2, ...)  | `status client failed (exit N)`                                                                       |
| empty reply (nc `-w` timeout exits 0 with nothing)            | `empty status reply (timed out after 2s, or protocol fault): ...restart`                              |
| non-empty reply without the sentinel                          | `daemon older than its forwarder: run bin/hooks-daemon restart`                                       |
| `read` status above 1                                         | `status line could not read its input (read status N)`                                                |

Neither client enabled is not a failure: the configured path is the python rung and no block is generated. Exit codes: relay `--no-fallback` 10 connect, 11 timeout, 12 I/O or oversized reply, 13 usage (`relay/hooks_relay.rs`); nc cannot tell a missing socket from a refused one (both exit 1), so a missing socket is decided by testing the socket file first. The block is confined to its own checkout (a `BASH_SOURCE` guard), is absent when both clients are disabled, and is stripped and re-applied on regeneration like the relay guard. Measured: about 0.011 s wall and 0.005 CPU-seconds against 0.11 s and 0.085 CPU-seconds.

### Performance Characteristics by Handler

| Handler                 | I/O Type                                  | Expected Latency |
| ----------------------- | ----------------------------------------- | ---------------- |
| `AccountDisplayHandler` | File read (`~/.claude/.last-launch.conf`) | \<1ms            |
| `ModelContextHandler`   | In-memory (from hook_input)               | \<0.1ms          |
| `GitBranchHandler`      | Subprocess (`git`)                        | 5-50ms           |
| `DaemonStatsHandler`    | In-process (`get_stats()` + `psutil`)     | \<2ms            |

### Total Expected Latency

Under normal conditions, the full status line handler chain completes in **10-60ms**, dominated by the git subprocess call. Without git, it completes in under 5ms.

---

## Supervisor Indicator: Session Scoping

`supervisor_indicator` renders the top hat (green armed, yellow dry-run, orange down, nothing when never configured). One daemon serves every session of a project, and both the supervisor status file and `/proc` are per project or per host, so a supervisor is **never** counted for a session just because it exists.

**Ownership rule.** A supervisor counts for the rendered session only when that session's id (the status-line input's `session_id`) is in `CLAUDE_CODE_SESSION_ID` in the environ of a process in the supervisor's own descendant tree (by `/proc/<pid>/stat` ppid). This is the rule the supervisor applies to its own sessions (Plan 00551); the daemon-side reader is `utils/process_tree_sessions.py`.

- Both resolution paths are held to it: the status-file pid, and the `/proc` scan for a `claude-supervise` process.
- No `session_id`, an unreadable environ, EPERM, or a vanished process means "not owned". The segment falls back to the existing orange (status file present) or nothing (never configured). It never raises.
- Caches are per session (`_SessionMemo`, bounded by `_MAX_TRACKED_SESSIONS`): the memoised `(pid, armed)` identity, the negative cache (Plan 00171) and the `/proc` walk interval. One session's result never colours or suppresses another's.
- Cost: an ownership check reads one `stat` per numeric `/proc` entry plus one `environ` per member of the candidate's subtree, so it is bounded by the process table. It runs only on a cache miss: a session that owns its supervisor pays it once and then only the `os.kill` liveness probe; a session that does not is held to the negative-cache TTL and the walk interval.
- `explain_segment` runs in a one-shot CLI with no session, so it reports the unscoped orange/none decision.

---

## Concurrency & Thread Safety (FIRST-CLASS CONCERN)

Status-line code is **inherently concurrent** — treat thread/process safety as a design constraint, not an afterthought:

- `handle()` runs on **every** render, and **multiple Claude sessions can share one daemon** (Plan 00127), so any shared on-disk file has concurrent readers/writers across processes.
- Several status files are also written by the **ccy PTY supervisor** — a *separate* process plus its `--worker` subprocess. `context_sidecar` writes a sidecar the supervisor reads; `supervisor_indicator` reads the `supervise/status-message.json` the supervisor writes and renders it ATTACHED to the top hat (Plan 00173).

Three non-negotiable rules (already honoured by `context_sidecar.py`, `thread_registry.py`, `supervisor_indicator.py` — mirror them in any new element):

1. **Writes are atomic-replace only.** Write to a private temp file (`.{name}.{pid}[.{tid}].tmp`), then `os.replace()` (atomic on POSIX). Never write a shared file in place; a reader must only ever see a **complete** file. Last writer wins. Skip stray `.*.tmp` files when scanning a directory.
2. **Reads are fail-silent and defensive.** A missing / malformed / partial / foreign-schema file yields **no segment**, never an exception — a broken status line is worse than a missing element. Wrap the `handle()` body so any unexpected error returns `HookResult(context=[])`.
3. **In-process shared mutable state is lock-guarded.** State touched from more than one thread (e.g. a poster's rate-limit counter) uses a `threading.Lock` around the check-and-update. Per-instance caches (e.g. `supervisor_indicator`'s memoised pid) are per-process — never assume you are the sole writer of a shared *file*.

The paired **writer-side** guidance lives at the top of `.claude/ccy/claude-supervise.py`; the handler package's `src/claude_code_hooks_daemon/handlers/status_line/CLAUDE.md` is an edit-guard pointer back to this section.

---

## Adding New Status Line Elements

### Step 1: Create Handler

Create a new file in `src/claude_code_hooks_daemon/handlers/status_line/`:

```python
"""My new status element handler."""

from typing import Any

from claude_code_hooks_daemon.constants import HandlerID, HandlerTag, Priority
from claude_code_hooks_daemon.core import AdvisoryResult
from claude_code_hooks_daemon.core.handler_bases import StatusLineHandlerBase


class MyElementHandler(StatusLineHandlerBase):
    """Display my element in the status line."""

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.MY_ELEMENT,  # Add to HandlerID first
            priority=Priority.MY_ELEMENT,      # Add to Priority first
            terminal=False,                     # MUST be False for status line
            tags=[HandlerTag.STATUS, HandlerTag.NON_TERMINAL],
        )

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """Always run for status events."""
        return True

    def handle(self, hook_input: dict[str, Any]) -> AdvisoryResult:
        """Generate status text."""
        # Include leading separator
        return AdvisoryResult(context=["| my-data"])
```

### Step 2: Register Constants

1. Add `HandlerIDMeta` to `src/claude_code_hooks_daemon/constants/handlers.py`
2. Add priority value to `src/claude_code_hooks_daemon/constants/priority.py`
3. Add to `HandlerKey` literal type in `handlers.py`

### Step 3: Export from Package

Add the import and `__all__` entry in `src/claude_code_hooks_daemon/handlers/status_line/__init__.py`.

### Step 4: Configure

Add to `.claude/hooks-daemon.yaml` under `handlers.status_line`.

### Step 5: Write Tests

Create `tests/handlers/status_line/test_my_element.py` with tests for `matches()` and `handle()`.

### Step 6: Implement `explain_segment()`

Required, not optional -- see "Self-Description" below. Without it the handler is abstract and `HandlerRegistry` silently drops it.

### Important Rules

- **Always set `terminal=False`** -- terminal handlers would stop the chain and suppress all subsequent status elements.
- **Always return `AdvisoryResult(context=[...])`** -- and note you no longer *can* deny: `StatusLineHandlerBase` narrows `handle()` to the advisory tier, so a refusal is a type error rather than something the wire silently discards.
- **Always fail silently** -- catch all exceptions and return `AdvisoryResult(context=[])`.
- **Include the `|` separator** in your output fragment.
- **Priority determines position** -- lower priority = further left in the status line.
- **Always implement `explain_segment()`** -- see the section below. Omitting it is not a lint warning: `StatusLineHandlerBase` (Plan 00369's `StatusLineSegmentHandler`) declares it abstract, so a handler without one fails to INSTANTIATE and silently vanishes from `HandlerRegistry` discovery -- no crash, no log, just a missing status segment.

---

## Self-Description (`explain_segment()`, Plan 00369)

Every concrete status-line handler also implements `explain_segment() -> SegmentExplanation` (`core/segment_explanation.py`), a second, deliberately READ-ONLY method distinct from `handle()`:

```python
@dataclass(frozen=True, slots=True)
class SegmentExplanation:
    glyphs: tuple[str, ...]      # every character/emoji this segment can render (may be empty)
    name: str                    # short human name, e.g. "Current Time"
    what_it_is: str              # 1-2 sentences, in general
    how_to_read: str             # what the values/variants mean
    current_value: str           # this project's current value, or why it is not shown now
```

**Why a second method, not just documentation in `handle()`'s docstring**: `hooks-daemon status-line-explained` (the CLI verb backing `/hooks-daemon status-line-explained`) needs a LIVE, per-project answer -- "what does 🧹 mean, and why is it showing `1 stale` right now" -- which only code can compute, not a static docstring. It is a separate method rather than a mode of `handle()` because `handle()` is allowed to WRITE state (`ContextSidecarHandler`'s sidecar, `MultithreadIndicatorHandler`'s heartbeat, `DowngradeIndicatorHandler`'s counters) and `explain_segment()` must never do that: it runs from a one-shot CLI process outside any real render, so a write there would corrupt state a REAL session's status line depends on (e.g. inflating the live `🧵 Y/X` thread count with a synthetic CLI-session heartbeat). Handlers with such a write path compute `current_value` from a read-only peek at the same on-disk state `handle()` would read (or, for `MultithreadIndicatorHandler`, the read-only half of `thread_registry` directly), never by calling `handle()`.

**What `current_value` says when it cannot know**: several segments (model name, context %, effort, the working-directory diff, an active downgrade, the live multithread count) only have a real value inside hook_input fields a live Claude Code render supplies -- a plain CLI invocation has none of them. Those report `current_value` as "not shown now" with the reason, rather than fabricate one.

**Completeness is enforced**, not just conventional:
`tests/unit/handlers/status_line/test_explain_segment_completeness.py` iterates the discovered status-line handler registry and asserts (1) every handler returns a non-empty `SegmentExplanation`, (2) every declared glyph appears in that handler's own MODULE source (not just its class body -- glyphs are usually module-level constants referenced by name), and (3) no `Handler` subclass in any status-line module is abstract -- the direct guard against the "silently vanishes from discovery" failure mode above.

**The CLI command**: `hooks-daemon status-line-explained` (alias `explain-status-line`; skill: `/hooks-daemon status-line-explained`) discovers every status-line handler, resolves each one's enabled/priority state from the project's `hooks-daemon.yaml` the same way `register_all` would, and renders a REFERENCE icon line (every enabled segment's glyphs, joined -- explicitly not a live render replay, for the reason above) followed by each segment's `what_it_is`/`how_to_read`/`current_value`, plus a `Not enabled:` section for disabled handlers. `--format json` emits the same data as a JSON array. See `docs/guides/HANDLER_REFERENCE.md`'s StatusLine Handlers section and the skill's `status-line-explained.md`.

---

## Troubleshooting

### Status line shows "⏳ hooks daemon loading…"

The daemon is still starting (a cold start can take 15-30 s under load). The status line never waits on the start: it
answers at once with this baseline line while the start carries on in the background, and the real status line returns
once the daemon answers. Only a start that has genuinely failed shows "DAEMON FAILED".

### Status line names a daemon-down state (Plan 00488, GitHub #72)

While the daemon cannot be reached, the status-line forwarder prints one line and exits 0. The exit code matters:
Claude Code renders nothing for a status line command that exits non-zero, so the outage line is only visible because
the exit is 0 (the catalogue's `daemon_down_exit_code`, next to `daemon_down_stdout`; a value event such as
`WorktreeCreate` keeps exit 1). `init.sh` picks the text in `ensure_daemon`, most specific first:

| Status line                                                        | State                                                                                                                     |
| ------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------- |
| `⏳ hooks daemon loading…`                                         | The daemon is starting; nothing is wrong.                                                                                 |
| `⏳ HOOKS DAEMON VENV BUILDING - wait, no action needed`           | The Plan 00456 self-heal is building this path's venv in the background.                                                  |
| `⚠️ HOOKS DAEMON VENV MISSING - see the session notice`            | A clone or leftover venv exists but no venv resolves and no build is running (failed, refused, opted out, damaged clone). |
| `⚠️ HOOKS DAEMON VERSION MISMATCH - upgrade needed`                | The clone and the tracked deployed assets name different versions.                                                        |
| `⚠️ HOOKS DAEMON NOT PROVISIONED - run: bash .claude/provision.sh` | A fresh client checkout (Plan 00477).                                                                                     |
| `⚠️ DAEMON FAILED`                                                 | Anything else: the start genuinely failed.                                                                                |

### Status line shows "DAEMON FAILED"

The daemon is not running and none of the states above applies. Check:

```bash
./bin/hooks-daemon status
./bin/hooks-daemon restart
```

### Status line shows "NO STATUS DATA"

All handlers returned empty context. Check:

- Are handlers enabled in `hooks-daemon.yaml`?
- Check daemon logs: `./bin/hooks-daemon logs`

### Status line shows "ERROR: ..."

The daemon returned an error. The jq in the hook script formats `.error` from the response. Check daemon logs for details.

### Git branch not showing

- Not in a git repository
- `git` command not found or not in PATH
- Git subprocess timed out (`Timeout.GIT_STATUS_SHORT`)
- Working directory from `hook_input` does not exist

### Memory not showing in daemon stats

The `psutil` package is not installed. It is an optional dependency.

### Account name not showing

- `~/.claude/.last-launch.conf` does not exist
- File does not contain `LAST_TOKEN="..."` pattern

### Context percentage always 0%

The `hook_input.context_window.used_percentage` field is not being provided by Claude Code or is null. The handler defaults to 0.

### Changing what appears in the status line

Edit `.claude/hooks-daemon.yaml` under `handlers.status_line`. Set `enabled: false` to hide elements, or adjust `priority` to reorder them. Restart the daemon after config changes.
