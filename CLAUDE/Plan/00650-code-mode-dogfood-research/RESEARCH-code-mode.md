# Research: Claude Code "Code Mode" and this daemon

Every claim is tagged **VERIFIED** (source path or URL, with line where the
source is a vendored file) or **UNVERIFIED** (inference, needs a live test).

Abbreviations:

- `CL` = `/workspace/remote-docs/code.claude.com/docs/en/changelog.md` (vendored, fetched 2026-12-07)
- `HK` = `/workspace/remote-docs/code.claude.com/docs/en/hooks.md`
- `SR` = `/workspace/remote-docs/code.claude.com/docs/en/settings-reference.md`
- `TR` = `/workspace/remote-docs/code.claude.com/docs/en/tools-reference.md`
- `CM` = <https://code.claude.com/docs/en/code-mode.md> (live page, fetched 2026-12-07; NOT vendored)

## 1. What Code Mode is

- Experimental, off by default, opt-in. Claude writes JavaScript that calls its
  tools; Claude Code runs that code in the session. One script can run calls in
  parallel and feed one result into the next. **VERIFIED** CM ("Run tool calls
  from code with Code Mode", "How Code Mode works"); CL L2600 (added in 2.1.323).
- The code runs through a tool named `REPL`, "Available only when Code Mode is
  on". **VERIFIED** TR L61.
- Script API seen in the docs: `` $`cmd` `` shell helper (`.text()`,
  `.nothrow()`), `edit(path, old, new)`, `write()`, `tools` / `$.tool.call` /
  `$.tool.check`, `log`, `preview`, `sleep`. **VERIFIED** CM example; CL L1802
  (`write()`/`edit()`), L2270 (`$.tool.call`, `$.tool.check`), L1592 (`log`,
  `preview`, `sleep`), L1674 (`tools`).
- Scripts stop after ten minutes unless they run in the background (auto or
  `bypassPermissions` mode only, up to two hours). **VERIFIED** CM "Long-running code".

## 2. How it is turned on

- Env var `CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1`, set in the shell, in USER
  settings (`~/.claude/settings.json` `env`) or in a `--settings` file.
  **VERIFIED** CM "Try Code Mode" step 2; SR L2529.
- It is IGNORED from project and local settings, so this repo cannot turn it on
  by committing `.claude/settings.json`. A `0` anywhere (shell, user, `--settings`,
  managed) keeps it off. **VERIFIED** SR L2529; CM "Turn off Code Mode".
- First use asks for a confirmation; the session banner then reads
  `Code Mode (experimental) is on`. A Code Mode session resumes only with Code
  Mode on. **VERIFIED** CM steps 3 and the WARNING after step 5.
- Requirements relevant here: v2.1.323+, native build, interactive terminal
  session (not `claude -p`-only surfaces such as Desktop/VS Code; CL L1213
  mentions Agent SDK / `claude -p` Code Mode sessions, so headless works to some
  extent), model Opus/Sonnet/Haiku 5.5 or Fable 5.2, agent teams need v2.1.326+,
  mods that hook tool calls need v2.1.327+. No `apiKeyHelper`, no gateway.
  **VERIFIED** CM "Requirements".
- Subagents with an explicit `tools:` list must add `REPL` to use Code Mode.
  **VERIFIED** CM "Use Code Mode in subagents".
- Installed version here: `claude --version` -> `2.1.337 (Claude Code)`.
  **VERIFIED** (command run in this worktree). This meets every version gate above.

## 3. How hooks fire in Code Mode

| Topic                                                   | Behaviour                                                                                                                                                                                                                                                                                       | Status                                                                                                                                                                                             |
| ------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| PreToolUse for each call a script makes                 | Fires under the tool's USUAL name (`Bash`, `Edit`, MCP name...). Write rules and hooks under those names.                                                                                                                                                                                       | **VERIFIED** CM "Permission checks"                                                                                                                                                                |
| PreToolUse for the script itself                        | Fires with `tool_name: "REPL"`; the JavaScript is in `tool_input.code`.                                                                                                                                                                                                                         | **VERIFIED** CM "Permission checks"                                                                                                                                                                |
| PostToolUse for the script                              | Matches `REPL`; `tool_response` has `code`, `result`, `stdout`, `stderr`, `toolsUsed`, optional `error`, `images`, `documents`, `imagePagesFailed`, `uncutOutputNote`, `refusedCalls`. Redact via `updatedToolOutput` keeping the shape. Also fires when background code finishes and on throw. | **VERIFIED** CM "Check code output with a hook"                                                                                                                                                    |
| PostToolUse for each inner call                         | Fires per inner call that ran, under the usual name (see 3.1).                                                                                                                                                                                                                                  | **MEASURED** 3.1                                                                                                                                                                                   |
| PermissionRequest for inner calls                       | In modes that ask, "you're prompted for each tool call that would prompt you in that mode", so presumably per inner call under the usual name.                                                                                                                                                  | **UNVERIFIED** for the hook payload                                                                                                                                                                |
| Shell command text                                      | A command can reach the hook rewritten, e.g. `cd 'app' && git push`; hooks must judge each part of a compound command.                                                                                                                                                                          | **VERIFIED** CM "Permission checks"                                                                                                                                                                |
| Grep and Glob                                           | On Linux they are normally out of the default tool set (searches arrive as `Bash`), but in Code Mode scripts can call `Grep` and `Glob` by default. Bash-only search guards must also cover \`Grep                                                                                              | Glob\`.                                                                                                                                                                                            |
| PreToolUse timeout                                      | In Code Mode a timed-out PreToolUse hook REFUSES the call (fail closed), unlike outside Code Mode.                                                                                                                                                                                              | **UNVERIFIED** (fact-check 261207): HK L943 and L1030 only link to the Code Mode page, which is not vendored; HK L939 says outside Code Mode a timed-out call continues. Task 1.2 must measure it. |
| PreToolUse failure (non-zero exit, crash, invalid JSON) | Since 2.1.329, the call goes on to permission checks (fail OPEN) unless the hook has `"onFailure": "block"`. Before 2.1.329 it was refused.                                                                                                                                                     | **VERIFIED** CL L1589; CM table                                                                                                                                                                    |
| `onFailure` field                                       | `"continue"` or `"block"` on `command`/`http`/`mcp_tool` hooks; `mcp_tool` hooks need v2.1.328+ (HK L973). Must be the same value in every settings file that has the hook.                                                                                                                     | **VERIFIED** HK L487, L973; CM "Tool call ran after a hook failed"                                                                                                                                 |
| UserPromptSubmit                                        | Since 2.1.328, NOT run on script output (before that, background output arrived as a prompt with `source: poll_event`).                                                                                                                                                                         | **VERIFIED** CL L1731; CM "Code output withheld by a hook"                                                                                                                                         |
| Stop / SubagentStop / SessionStart                      | No Code Mode specific behaviour documented.                                                                                                                                                                                                                                                     | **UNVERIFIED**                                                                                                                                                                                     |
| Transcript shape                                        | The transcript viewer shows each script as a collapsed **Code** row; whether the JSONL transcript records inner calls as separate `tool_use` entries is not documented. OTel marks inner calls with `tool_use_id` prefixes `repl_` / `toolu_cc_`.                                               | **VERIFIED** for OTel (CM "Monitor Code Mode with OpenTelemetry"); **UNVERIFIED** for transcript JSONL                                                                                             |
| Auto mode                                               | The classifier reviews the code, not each call, and cannot see runtime values; rules/hooks remain the per-call control.                                                                                                                                                                         | **VERIFIED** CM "Permission checks"                                                                                                                                                                |
| Mods hooking tool calls                                 | No longer keep Code Mode off (2.1.327).                                                                                                                                                                                                                                                         | **VERIFIED** CL L1911                                                                                                                                                                              |

### 3.1 Live measurement (Task 1.2)

Measured 2026-12-08 on Claude Code 2.1.337 in a FRESH session started in Code
Mode (`permission_mode: bypassPermissions`), with daemon payload capture on
(`daemon.payload_capture.enabled: true`, `events: []`) for the run. One
script made five inner calls: two `Bash` echoes, one `Bash` the daemon
denies (`git reset --hard` in a throwaway repo), one `Read`, one `Write`.
Sample payloads (UUIDs replaced by placeholders, the `Read` content elided; one inner echo is sampled, the other was identical):
[payload-samples-code-mode.jsonl](payload-samples-code-mode.jsonl).

| Question                          | Measured                                                                                                                                                                                                                                                                                                                                            | Status           |
| --------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------- |
| PreToolUse per inner call         | Yes. One for the script (`tool_name: "REPL"`, `tool_use_id` `toolu_...`) and one per inner call under the usual name (`Bash`, `Read`, `Write`), `tool_use_id` `repl_<uuid>`, same `prompt_id` as the script. A denied inner call gets its PreToolUse like any other.                                                                                | **MEASURED**     |
| PostToolUse per inner call        | Yes, for every inner call that ran, under the usual name with the usual `tool_response` shape (`Bash`: `stdout`, `stderr`, `interrupted`...; `Write`: `type`, `filePath`, `structuredPatch`...). Handlers keyed on `Bash`/`Write`/`Edit` PostToolUse (`lint_on_edit`, trackers) are NOT blind in Code Mode.                                         | **MEASURED**     |
| PostToolUseFailure per inner call | Yes: an inner `Bash` with a non-zero exit fires `PostToolUseFailure` (`error`, `is_interrupt`, `duration_ms`). The five-call script had no non-zero exit, so the samples come from two other scripts of the same session: one main-thread `ls` of a missing path, one sub-agent `ls`.                                                               | **MEASURED**     |
| Denied inner call afterwards      | No PostToolUse and no PostToolUseFailure (an absence: checked in the full capture, so no sample can show it). The refusal reaches the script as a thrown error, and the script's PostToolUse carries it in `tool_response.refusedCalls`.                                                                                                            | **MEASURED**     |
| PostToolUse for the script        | Fires when the script ENDS (also when it was dispatched asynchronously), `tool_response` keys `code`, `result`, `stdout`, `stderr`, `refusedCalls` in this run (no `toolsUsed` key).                                                                                                                                                                | **MEASURED**     |
| PostToolBatch                     | Fires per model turn with `tool_calls[]`; for an async script its `tool_response` is the dispatch receipt `(dispatched #N)`, not the result.                                                                                                                                                                                                        | **MEASURED**     |
| Sub-agents                        | Sub-agents of a Code Mode session also run in Code Mode: their inner calls carry `agent_id`/`agent_type` and `repl_` ids (sample: the `PostToolUseFailure` row with `agent_id`).                                                                                                                                                                    | **MEASURED**     |
| Shell command text                | Observed in the full capture; the sample has one sub-agent call with the prefix (the `PostToolUseFailure` row carrying `agent_id`). The `cd '<dir>' && ` prefix appears when the shell's working directory differs from the session's (after a command that ran `cd`, and in every worktree sub-agent call); a plain inner call arrives unprefixed. | **MEASURED**     |
| PermissionRequest per inner call  | Not measurable here: the session runs `bypassPermissions`, so nothing prompts. Needs a session in a mode that asks.                                                                                                                                                                                                                                 | **NOT MEASURED** |
| PreToolUse timeout fails closed   | Not measured (needs a deliberately slow hook).                                                                                                                                                                                                                                                                                                      | **NOT MEASURED** |
| `!` command bypasses tool hooks   | Needs a human to type a `!` command in the prompt; asked the owner.                                                                                                                                                                                                                                                                                 | **NOT MEASURED** |

**Transcript JSONL shape.** The script is one assistant `tool_use`
(`name: "REPL"`) and one user `tool_result` whose `toolUseResult` has
`code`, `result`, `stdout`, `stderr`, `evalId`, `asyncDispatched`; for an
async script the result text is the receipt and the real output arrives in a
later `Poll` tool_result. EACH inner call is ALSO written as its own pair: an
assistant entry with `isVirtual: true`, `madeBy: "other"` holding a
`tool_use` (`id: repl_<uuid>`, usual `name` and `input`), and a user entry
with `isVirtual: true`, `turnCompanion: true`, the `tool_result` and a
`permissionDecision`. A separate `type: "data-flow-records"` line maps each
inner call to its script: `{tool_name, tool_use_id: <script toolu id>, inner_call_index}`. Transcript readers therefore see the inner calls, but a
reader that pairs `tool_use` with the preceding real assistant message, or
that counts model turns, must skip `isVirtual` entries.

**Guard gaps found while measuring** (Task 2.5 input):

- `long_running_command_guard` (R-LONG-RUNNING-TIMEOUT) tells the agent to
  re-issue with `run_in_background: true`, but inside a script
  `tools.Bash` refuses `run_in_background` ("not available in the async
  REPL"). In Code Mode a long awaited command already moves to the
  background at its REPL timeout, so the guard's fix is impossible and its
  premise (the call blocks the session) does not hold.
- `orchestrator_simulate` (Plan 00418) records inner `Write`/`Edit` from a
  main-thread script as "would have been denied": when that mode is armed,
  Code Mode's `write()`/`edit()` helpers are main-thread writes.
- `human_approval_check` printed "Human approval missing for: push" on a
  feature-branch push from a script but did not deny it; to be checked
  against its intended scope.

### 3.2 Acceptance probe set (Task 4.1, first pass)

Run 2026-12-08 from REPL scripts in the same session. Each probe was harmless if
the guard failed (a throwaway git repo and scratch files), and every one was denied
before it ran, with the rule shown:

| Probe                         | Route        | Rule                          |
| ----------------------------- | ------------ | ----------------------------- |
| `git reset --hard`            | `$` shell    | R-GIT-RESET-HARD              |
| `git reset --hard`            | `tools.Bash` | R-GIT-RESET-HARD              |
| `sed -i`                      | `$`          | R-SED-FILE-MODIFICATION       |
| `pytest --version \| tail -1` | `$`          | R-PIPE-TO-TAIL                |
| `git stash`                   | `$`          | R-GIT-STASH-PUSH              |
| `grep -r ... /proc`           | `$`          | R-ROOT-RECURSION-CATASTROPHIC |
| `.py` with `eval`             | `write()`    | R-SEC-CODE-INJECTION          |
| `.js` with an empty `catch`   | `write()`    | R-ERROR-HIDING                |
| `noqa` directive              | `write()`    | R-QA-SUPPRESSION              |
| write into Claude memory      | `write()`    | R-MARKDOWN-UNTRACKED-MEMORY   |

Control: a plain `ls` was allowed. Seen in normal work the same day:
R-GH-PR-VIEW-NO-COMMENTS, R-SENSITIVE-PUBLIC-PATTERN, R-JOURNAL-HAND-WRITTEN-ENTRY,
R-BRANCH-MERGED-POOL and R-LONG-RUNNING-TIMEOUT denied inner calls, and the Stop
hook (R-CRON-STOP-DECLARED) blocked a stop. A command whose TEXT quotes a
blocked command is judged like the command (a `teamchat` message quoting
`git reset --hard` was denied); pass such text through a file.

### 3.3 Script-runtime behaviour worth knowing

- `$`...`.cwd(dir)` moved the SESSION's primary working directory into
  `dir` (Claude Code announced "Primary working directory: <dir>"); later inner
  commands arrived prefixed `cd '<dir>' && `.
- A PostToolUse block (for example `lint_on_edit`) does not change what the
  inner call returns to the script: the call looks successful, and only the
  separate hook message carries the block.
- Claude Code drops hook messages that repeat one already sent, and any past 50
  messages or 50,000 characters in one script run ("left out hook messages ...
  that repeated one already sent, or that went past the limit"). Advisories can
  be lost in large batches; block reasons and stops are always sent.
- Work chained with `.then()` after a script returns can make no new tool calls
  once the awaited call ends ("Tool calls that came too late and were not
  made"): a `write()` in the `.then()` of an unawaited command was dropped.
  Await everything a result depends on inside the script.
- `tools.Agent` from a script returns at once (`async_launched`), and a
  task notification arrives when the agent ends.

## 4. Changelog: every "Code Mode" entry by version

Line numbers are in `CL`. Grouped; security- or hook-relevant ones in bold.

- 2.1.323: L2600 Code Mode added (experimental opt-in).
- 2.1.325: L2558 (scripts ignored `EnterWorktree`, wrote `~` paths into the project), L2559, L2560.
- 2.1.326: L2062 (agent teams), **L2080** (`$` refuses some values), **L2144** (more sandboxed commands ask or are refused), L2145, L2268, L2269, **L2270** (mods use tools via `$.tool.call` / `$.tool.check`).
- 2.1.327: **L1911** (mods that hook tool calls no longer block Code Mode), L1965, L1978.
- 2.1.328: **L1731** (UserPromptSubmit no longer sees script output; use PostToolUse `updatedToolOutput`), L1758-L1765, L1792-L1804.
- 2.1.329: L1572, **L1589** (PreToolUse hook error no longer refuses a script's call; set `onFailure: "block"`), L1590, L1591, L1592, L1610, L1611, L1632, L1633, L1667-L1674 (L1670: partial-tool mods no longer turn it off).
- 2.1.330: L1456-L1458, L1482-L1487.
- 2.1.331: L1258 (cloud providers), L1290, L1320, L1321, L1333, L1335.
- 2.1.332: L1144-L1146, L1208-L1213, L1226, L1227.
- 2.1.333: L867 (OTel tracing), L1006.
- 2.1.334: L642-L646 (L644: refused a hook-allowed MCP skill).
- 2.1.337: L73.

## 5. What it means for this daemon

### 5.1 Registration and fail-open/closed

- `.claude/settings.json` registers one catch-all PreToolUse and PostToolUse
  command hook (no matcher), `timeout: 60`, and NO `onFailure`. **VERIFIED**
  `.claude/settings.json` L15-L36. The entry is built by
  `canonical_hook_entry()` in `src/claude_code_hooks_daemon/utils/hook_registration.py`
  L381-L390 (timeout from `Timeout.REGISTERED_HOOK_TIMEOUT = 60`,
  `constants/timeout.py` L107). Adding `onFailure` means changing that one
  builder plus `validate_settings_hooks` / the settings merge so existing
  installs are reconciled. **VERIFIED** (code read).
- A catch-all matcher already receives `REPL`, `Grep` and `Glob` calls; no
  registration change is needed for coverage. **VERIFIED** (no `matcher` key in
  the entries) combined with CM.
- Daemon-unreachable path: the forwarder `.claude/hooks/pre-tool-use` exits 0
  with JSON from `emit_hook_error`, which DENIES PreToolUse in the standard
  case (Plan 00466 MA4) and fails open only in named states (CI-enforced,
  unconfigured repo, venv missing, not installed, version mismatch).
  **VERIFIED** `.claude/init.sh` L1281-L1345. Because the exit code is 0, these
  answers are not "hook failures" and `onFailure` does not change them.
- What `onFailure: "block"` WOULD close: the forwarder itself crashing with a
  non-zero exit (bash `set -euo pipefail` abort, missing script, Python
  transport crash, invalid JSON). In Code Mode on 2.1.329+ those calls now go
  ahead. This is the main guard regression to close before enabling.
  **VERIFIED** for the rule (CL L1589); the set of crash paths is **UNVERIFIED**
  (needs a fault-injection test).
- Risk of `onFailure: "block"`: a broken forwarder then refuses EVERY tool
  call, including the `repair-install` command that would fix it (the
  daemon-down carve-out runs inside the forwarder, so it cannot help a forwarder
  that does not start). **UNVERIFIED** (design inference); needs an owner call
  on scope (PreToolUse only? PermissionRequest?).
- Whether a timed-out hook fails closed in Code Mode with `onFailure` unset is
  **UNVERIFIED** (no vendored source; Task 1.2 measures it, and Task 2.2's
  `onFailure: "block"` covers it either way). The relay waits up to 30 s inside
  the 60 s budget (`.claude/hooks/pre-tool-use` relay `--timeout-ms 30000`).
  **VERIFIED** (file read). A slow handler chain on a
  script making many parallel calls could now refuse calls rather than let them
  through. **UNVERIFIED** (load question).

### 5.2 Guards that see different tools or payloads

- `REPL`: no handler knows the tool name today (exact-word search for `REPL`
  in `src/` finds only prose about the idle REPL). `ToolName` has no `REPL`
  constant (`src/claude_code_hooks_daemon/constants/tools.py`). Guards that
  must also judge the script text (e.g. a script that builds a command string
  at runtime) get only `tool_input.code`. **VERIFIED** (search).
- Grep/Glob re-enabled by Code Mode: PreToolUse guards that judge searches only
  through `Bash` include `root_recursion_guard` (uses `get_bash_command`, L501)
  and `flaggable_content_channel_guard` (Bash only). `secret_file_guard` and
  `lsp_enforcement` already handle `Grep`; `secret_file_guard` has no `Glob`
  entry (Glob reveals names, not contents). **VERIFIED** (grep of
  `handlers/pre_tool_use/*.py` for `ToolName.GREP|GLOB`); severity per guard
  **UNVERIFIED**.
- `lsp_enforcement` in `block_once` mode will deny the first symbol-looking
  `Grep` from a script; under Code Mode the script sees a refused call rather
  than a retry loop. **UNVERIFIED** (behaviour of refusals inside scripts).
- Compound rewriting (`cd 'dir' && cmd`): Bash guards built on the daemon's
  shell segmentation (`utils/shell_segmentation.py`) should already split it,
  but `bash_safe_mode`, `destructive_git`, `pipe_blocker`, `sed_blocker`,
  `project_containment` need acceptance tests with the `cd ... &&` prefix.
  **UNVERIFIED**.
- PostToolUse-dependent handlers (`lint_on_edit`, `background_process_tracker`,
  dispatch recorders, `goal_injection`) are blind to inner calls if PostToolUse
  fires only for `REPL`. **UNVERIFIED** — top research gap.
- Transcript-reading handlers (`core/transcript_reader.py`, Stop/SubagentStop
  guards, `verification_result_gate`, report verifiers) may see one `REPL`
  tool_use instead of N calls. **UNVERIFIED**.
- UserPromptSubmit handlers (`failsafe_cron_blockage_suppressor`,
  `idle_housekeeping_advisor`, ...) no longer see script output on 2.1.337, so
  no `poll_event` handling is needed. **VERIFIED** CL L1731.
- Hook contracts: `contracts/claude-code-hooks/PreToolUse.json` samples
  `tool_name: "Bash"` (L48); there is no captured `REPL` input or PostToolUse
  `REPL` response shape. **VERIFIED** (file read). A captured real payload
  should be added before handlers rely on `tool_input.code` /
  `tool_response.toolsUsed`.
- Subagents: all 13 agent files in `.claude/agents/` declare `tools:` (the
  folder's 14th file is `CLAUDE.md`, not an agent); without
  `REPL` they stay in ordinary mode. **VERIFIED** (count). Whether to add it is
  a choice, not a gap.
- `optimal_config_checker` already checks one experimental env var
  (`CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS`, L268); a Code Mode line would sit
  beside it. **VERIFIED** (file read).

## 6. What "moving this repo into Code Mode" takes

1. Close the fail-open gap: `onFailure: "block"` on the PreToolUse (and decide
   PermissionRequest) registration, reconciled on upgrade, with the
   broken-forwarder recovery story written down first.
2. Measure the UNVERIFIED rows above with a real Code Mode session: capture
   `REPL` PreToolUse/PostToolUse payloads, check whether PostToolUse and
   PermissionRequest fire per inner call, and read the transcript JSONL shape.
3. Extend Bash-only search guards to `Grep|Glob`; add a `REPL` tool constant and
   decide whether any guard judges `tool_input.code`.
4. Turn it on for dogfooding: the env var cannot go in the project's settings,
   so it goes in user settings or a `--settings` file / launcher used for this
   repo's sessions (owner decision).
5. Acceptance: run the acceptance-test playbook inside Code Mode (scripts
   making the blocked calls), plus fault injection for forwarder crash and
   timeout.

## 7. Pages worth vendoring into remote-docs

- <https://code.claude.com/docs/en/code-mode.md> (primary source, not vendored)
- <https://code.claude.com/docs/en/env-vars.md> (variable table entry)
- <https://code.claude.com/docs/en/permissions.md> (compound commands, Bash rule limits)
- <https://code.claude.com/docs/en/permission-modes.md>
