# Debugging Hooks: Introspecting Event Flow

**Critical for handler development**: This tool lets you capture exact hook event sequences for any Claude Code scenario, enabling surgical precision when deciding which events to hook and what data to inspect.

## Why This Matters

Before writing handlers, you need to understand:

- **Which events fire** for a given Claude Code workflow (planning mode, git operations, file edits, etc.)
- **What order** events fire in
- **What data** is available in each event's `hook_input`
- **How events relate** (e.g., PreToolUse → PostToolUse → SubagentStop chains)

Without introspection, you're guessing. With it, you're surgically precise.

## The Debug Tool

**Location**: `scripts/debug_hooks.sh`

**Purpose**: Injects boundary markers into daemon logs, captures all DEBUG-level logs between markers, filters to only the debug session.

### Usage

```bash
# 1. Start debug session with descriptive message
./scripts/debug_hooks.sh start "Testing planning mode workflow"

# 2. Perform your test scenario in Claude Code
# Example: Enter planning mode, create a plan, exit planning mode

# 3. Stop session - automatically dumps filtered logs
./scripts/debug_hooks.sh stop
```

### Output

Logs are saved under `untracked/scratch/` and displayed in terminal; `stop`
prints the log's path. They are in-repo, so a capture survives a container
restart.

Example output:

```
2026-01-27 04:37:27,189 [INFO] === START BOUNDARY: Testing planning mode ===
2026-01-27 04:37:27,475 [DEBUG] Routing PreToolUse event to chain with 17 handlers
2026-01-27 04:37:27,832 [DEBUG] Routing PostToolUse event to chain with 4 handlers
2026-01-27 04:37:32,469 [DEBUG] Routing SubagentStart event
2026-01-27 04:37:34,040 [INFO] === END BOUNDARY ===
```

## Raw Payload Capture (`daemon.payload_capture`)

`scripts/debug_hooks.sh` shows what the daemon *did* with an event. When you instead
need the **exact JSON Claude Code sent** — every field, verbatim — enable
**daemon-side payload capture**. The forwarder is dumb transport; the daemon receives
every `{event, hook_input}` envelope, so capture lives there, is driven by the tracked
`hooks-daemon.yaml` config, and is applied by a **daemon restart** — never a Claude
Code relaunch.

```yaml
# .claude/hooks-daemon.yaml
daemon:
  payload_capture:
    enabled: true      # off by default
    dir: null          # null = <daemon untracked>/payload-capture
    events:            # empty list = all events
      - Status         # scope to just status-line renders
```

```bash
# Apply the config (restart the daemon — NOT Claude Code):
./bin/hooks-daemon restart

# ...work in Claude Code; the daemon appends each payload as one JSON line...

# Inspect what was sent for a given event:
cat untracked/payload-capture/Status.jsonl        # one status render per line
```

**Properties**:

- **Off by default** — ships dormant (`enabled: false`); a downstream project opts in.
- **Any event type** — every event funnels through the daemon, so each lands in its
  own `<event_name>.jsonl`; the `events` allow-list scopes capture (empty = all).
- **Config-driven, restart-applied** — toggled in the tracked config and picked up by a
  daemon restart. No environment side-channel, no Claude Code relaunch.
- **Non-invasive** — capture never alters the payload or the daemon response; the
  `_system` control channel is never captured; a write failure is logged (not silently
  swallowed) and dispatch proceeds normally.

**Primary use case — agent-thread identity**: capturing the `Status` event reveals the
`session_id` / `transcript_path` behind each status-line render. Because a **background
agent** is a full independent session (its own `session_id`, its own bar) while a
**Task-tool subagent** shares the parent session and renders only an agent-panel row
(`subagentStatusLine`), the capture file is how you empirically confirm *which* thread
triggered a bar and *whose* identity it carried — multiple sessions on one host/project
share one daemon, so the daemon sees every session's Status renders.

## Probing a Handler by Hand (`hooks-daemon probe`)

To read one handler's verdict without driving Claude Code, send it a
hand-built payload. **Mark the payload as a probe.** The daemon writes every
decision to `verdicts.jsonl`, and a probe arriving through `.claude/hooks/` looks
exactly like an agent's tool call. An unmarked probe is recorded as REAL
traffic and skews every figure drawn from the log. That includes the
orchestrator-simulate record that Plan 00418's enforcement decision is read
from, so the damage is not cosmetic.

The marker is the `synthetic_source` field on the payload. Its value names
the producer. For a hand-sent probe that value is **`manual-probe`**. The
classifier lives in `src/claude_code_hooks_daemon/daemon/synthetic_traffic.py`.

**Use the helper.** It sets the marker for you:

```bash
bin/hooks-daemon probe PreToolUse --json '{"tool_name":"Bash","tool_input":{"command":"ls -la"}}'
bin/hooks-daemon probe PreToolUse --file "$dir/payload.json"   # dir=$(bin/hooks-daemon scratch new probe --ttl 5m)
bin/hooks-daemon probe PreToolUse --as sub --json '{"tool_name":"CronDelete","tool_input":{"id":"x"}}'
```

A fixture tree a probe or review harness generates goes in an entry made by
`bin/hooks-daemon scratch new <name>` inside your scratch session directory,
and the harness removes its own tree when it finishes (or you run
`bin/hooks-daemon scratch retire <name>`: it removes only your own session's
entries it can prove hold no value, now, and names the reason for each refusal;
`--dry-run` only reports; `bin/hooks-daemon scratch retire --worktree <path>`
disposes a finished linked worktree's own scratch, plus any plain entries
named after the path, or many worktrees at once with `--worktree-manifest <file>`, so a plain
`git worktree remove` and `delete-branch` can follow). Scratch is removed once
its limit is up; anything worth keeping is filed where git carries it.

It sends the payload through the project's own entry point
(`.claude/hooks/<event>`) and prints the decision, the reason and the raw
response. Before sending, it fills in anything the payload leaves out:

- `synthetic_source: manual-probe`
- `probe_as`, the thread the probe stands for (see below). It is set only on
  an event that can carry `agent_id`, and is `main` unless you pass
  `--as sub`.
- `hook_event_name`
- `cwd`, set to the project root
- a fresh `session_id` (`manual-probe-<hex>`), so a handler with a
  once-per-session or disclosure-ladder behaviour answers as it would on a
  first fire. Set `session_id` yourself to probe a repeat.

A payload that already carries its own `synthetic_source` keeps it. A
`synthetic_source` that is empty or not a string is refused, because the log
would ignore it. The event can be spelled `PreToolUse`, `pre-tool-use` or
`pre_tool_use`. The exit code is 0 when the daemon answered, whatever it
decided. It is 1 when there was no verdict: the daemon was not reached,
rejected the event, or answered with something that is not JSON. It is 2 when
the payload or event was wrong, and nothing was sent.

**Probing a command a guard matches:** put the payload in a file and use
`--file`. The guard judges your own Bash command's text. A `--json` or `echo`
argument that spells out `git reset --hard` is therefore denied before the
probe ever runs.

**`probe_as`: the thread a probe stands for.** A fabricated event is neither
a real main thread nor a subagent. So `core/handler_scope.py`'s
`scope_admits` refuses a synthetic event for every handler scoped `MAIN` or
`SUB` unless the event names its thread:

- `"probe_as":"main"` stands for the main thread, and carries no `agent_id`.
- `"probe_as":"sub"` stands for a subagent, and carries
  `"agent_id":"manual-probe-agent"` (`PROBE_AGENT_ID`). That is the one fixed
  identity for a probe, deliberately not the shape of a real agent id. A
  probe carrying a real teammate's id is refused.

The scoped handlers today are `auto_continue_stop`, `cron_stop_enforcer` and
`teammate_reap_advisor` (`MAIN`), and `subagent_cron_delete_blocker` (`SUB`).
The `orchestrator_simulate` project handler applies the same rule through
`acts_as_main_thread`. Without `probe_as`, a probe of one of these is answered
as if the handler were not there. Measured: a marked Stop probe with no
`probe_as` answers `{}`, and with `"probe_as":"main"` it is blocked with
`R-STOP-NO-REASON`.

`probe_as` is honoured only when `synthetic_source` is a probe source
(`PROBE_CLASS_SOURCES`):

- `manual-probe`, a probe sent by hand;
- `transport-verify`, the transport toggle's own verification probes;
- `test-probe`, a test or QA script probing the live daemon;
- `socket-stdin-test`, the forwarder socket-stdin integration test.

A harness run, a cron tick or a supervisor-generated event cannot claim a
thread. It keeps the refusal
whatever it carries, and the helper warns when a caller-supplied source makes
`probe_as` inert. Handlers that record state about real agents ignore
synthetic events entirely: sub-agent report persistence, the status-line cache
aggregator, the goal ledger and goal signal, and the human-blocked marker
that silences a session's failsafe cron. `auto_continue_stop`'s own
`stop-events.jsonl` tags a probe's line with `"synthetic"`.

**Piping a raw payload instead:** set the fields yourself.

```bash
echo '{"tool_name":"Bash","tool_input":{"command":"ls -la"},"synthetic_source":"manual-probe","probe_as":"main"}' \
  | bash .claude/hooks/pre-tool-use
```

`tests/integration/test_documented_hook_probes_are_marked.py` fails in three
cases:

- a document sends a payload to a hook entry point or to the daemon socket
  without `synthetic_source`;
- it teaches such a probe but never shows the helper;
- an inline probe (an `echo` payload, or `probe --json`) is denied by this
  project's own handlers before it is sent.

There is no exemption. `tests/acceptance/test_documented_stop_probe.py`
sends the Stop probe the debugging docs teach through the live entry point,
and asserts that it is blocked.

`tests/integration/test_live_probes_are_marked.py` holds code to the same
rule. Any acceptance or integration test, or script under `scripts/`, with a
route to the live daemon must mark each payload with a probe-class source.
The routes are this repository's `.claude/hooks/` entry points, the acceptance
`daemon_socket` fixture, and the live socket. A payload for an event that can
carry `agent_id` also needs `probe_as`. A status-line payload has no
`hook_event_name` (the transport injects it), so on the status-line route the
guard knows it by its shape: fields only the daemon's status-line schema
declares, such as `model` and `workspace`. A test that starts its own daemon
in a temporary directory writes to a log deleted with it, and is not judged.

## Workflow: From Scenario to Handler

### Step 1: Identify Scenario

Examples:

- "Entering planning mode"
- "Creating git commits"
- "Running tests after code changes"
- "User says 'continue'"

### Step 2: Capture Event Flow

```bash
./scripts/debug_hooks.sh start "Scenario: User enters planning mode"

# In Claude Code session:
# - User types request that triggers EnterPlanMode
# - Claude enters planning mode
# - Claude exits planning mode

./scripts/debug_hooks.sh stop
```

### Step 3: Analyse Logs

Look for:

1. **Event Types**: Which events fired?

   ```
   PreToolUse event to chain    # Tool about to execute
   PostToolUse event to chain   # Tool finished
   SubagentStart event          # Subagent spawned
   SubagentStop event           # Subagent completed
   ```

2. **Tool Names**: What tools were called?

   ```
   [DEBUG] Handler checking tool: EnterPlanMode
   [DEBUG] Handler checking tool: ExitPlanMode
   [DEBUG] Handler checking tool: Read
   ```

3. **Event Data**: What's in `hook_input`?

   ```
   [DEBUG] hook_input: {
     "tool_name": "EnterPlanMode",
     "tool_input": {...},
     "context": {...}
   }
   ```

4. **Handler Execution**: Which handlers ran?

   ```
   [DEBUG] Handler destructive_git matched event
   [DEBUG] Handler tdd_enforcement matched event
   ```

### Step 4: Design Handler

Based on logs, decide:

**Which event type?**

- `PreToolUse` - Before tool executes (can block/modify)
- `PostToolUse` - After tool succeeds (can validate/enhance)
- `SubagentStop` - When subagent completes (can remind/report)
- `UserPromptSubmit` - User input (can auto-continue/inject context)

**What to match on?**

```python
def matches(self, hook_input: dict) -> bool:
    # From logs, you know exactly what's in hook_input
    tool_name = hook_input.get("tool_name")
    tool_input = hook_input.get("tool_input", {})

    # Match on specific tool
    if tool_name == "EnterPlanMode":
        return True

    # Match on tool input data
    if tool_name == "Bash" and "git commit" in tool_input.get("command", ""):
        return True

    return False
```

**What action to take?**

```python
def handle(self, hook_input: dict) -> GatingResult:
    # From logs, you know what data is available
    tool_input = hook_input.get("tool_input", {})

    # Block action — only available because this is a PreToolUse handler.
    # On an event that cannot refuse, the narrowed result type rejects this.
    return GatingResult(
        decision=Decision.DENY,
        reason="Blocked because X"
    )

    # NOTE: there is no "modify the tool call" option. A handler allows,
    # denies, or adds context — it never rewrites tool_input.

    # Advisory warning
    return GatingResult(
        decision=Decision.ALLOW,
        context=["⚠️ Warning: this might..."]
    )
```

## Example: Debugging Planning Mode

### Scenario

We want to inject custom context when Claude enters planning mode.

### Capture

```bash
./scripts/debug_hooks.sh start "Planning mode entry and exit"

# In Claude Code: Trigger planning mode
# User: "Plan how to implement feature X"

./scripts/debug_hooks.sh stop
```

### Analyse Output

```
[DEBUG] Routing PreToolUse event to chain with 17 handlers
[DEBUG] Handler checking tool: EnterPlanMode
[DEBUG] hook_input: {
  "tool_name": "EnterPlanMode",
  "tool_input": {},
  "context": {...}
}
[DEBUG] Handler matched: false (no handlers for EnterPlanMode)
[DEBUG] Request processed in 0.41ms

[DEBUG] Routing SubagentStart event to chain with 2 handlers
[DEBUG] hook_input: {
  "agent_type": "Plan",
  "prompt": "Plan how to implement feature X",
  ...
}

[DEBUG] Routing SubagentStop event to chain with 3 handlers
[DEBUG] hook_input: {
  "agent_type": "Plan",
  "result": "...",
  ...
}
```

### Insights

1. **EnterPlanMode fires PreToolUse** - we can intercept before planning starts
2. **SubagentStart fires with agent_type="Plan"** - we can detect plan agent spawning
3. **SubagentStop fires when plan completes** - we can remind/validate after planning

### Handler Decision

```python
# Option 1: Intercept before planning starts (PreToolUse)
class PlanningModePrep(PreToolUseHandlerBase):
    def __init__(self) -> None:
        super().__init__(name="planning-mode-prep", priority=30, terminal=False)

    def matches(self, hook_input: dict) -> bool:
        return hook_input.get("tool_name") == "EnterPlanMode"

    def handle(self, hook_input: dict) -> GatingResult:
        return GatingResult(
            decision="allow",
            context="📋 Entering planning mode. Remember to:\n"
                   "- Consider architecture trade-offs\n"
                   "- Plan for testability"
        )

# Option 2: Detect plan agent (SubagentStart)
class PlanAgentDetector(SubagentStartHandlerBase):
    def __init__(self) -> None:
        super().__init__(name="plan-agent-detector", priority=10, terminal=False)

    def matches(self, hook_input: dict) -> bool:
        return hook_input.get("agent_type") == "Plan"

    def handle(self, hook_input: dict) -> AdvisoryResult:
        return AdvisoryResult(
            decision="allow",
            context="🎯 Plan agent started - architectural planning mode active"
        )

# Option 3: Validate after planning (SubagentStop)
class PlanValidator(SubagentStopHandlerBase):
    def __init__(self) -> None:
        super().__init__(name="plan-validator", priority=20, terminal=False)

    def matches(self, hook_input: dict) -> bool:
        return hook_input.get("agent_type") == "Plan"

    def handle(self, hook_input: dict) -> BlockingResult:
        result = hook_input.get("result", "")

        # Check if plan mentions tests
        if "test" not in result.lower():
            return BlockingResult(
                decision="allow",
                context="⚠️ Plan doesn't mention testing strategy"
            )

        return BlockingResult(decision="allow")
```

## Common Scenarios to Debug

### Git Operations

```bash
./scripts/debug_hooks.sh start "Git commit workflow"
# Perform: git add, git commit, git push
./scripts/debug_hooks.sh stop
```

Look for: `Bash` tool with `git` commands in PreToolUse events

### File Editing

```bash
./scripts/debug_hooks.sh start "File edit and validation"
# Perform: Edit file, run linter
./scripts/debug_hooks.sh stop
```

Look for: `Edit`/`Write` tools in PreToolUse, validation in PostToolUse

### Test Running

```bash
./scripts/debug_hooks.sh start "Test execution after code change"
# Perform: Edit code, run tests
./scripts/debug_hooks.sh stop
```

Look for: `Bash` tool with test commands, timing between Edit and Bash

### User Prompts

```bash
./scripts/debug_hooks.sh start "User types 'continue'"
# Type: continue
./scripts/debug_hooks.sh stop
```

Look for: UserPromptSubmit event with prompt text

## Tips

### 1. Be Specific with Boundary Messages

```bash
# Good
./scripts/debug_hooks.sh start "Testing EnterPlanMode → ExitPlanMode sequence"

# Bad
./scripts/debug_hooks.sh start "test"
```

### 2. Keep Test Scenarios Simple

Capture one workflow at a time. Complex scenarios create noisy logs.

### 3. Look for Patterns, Not One-Offs

If you see an event fire once, test again to confirm it's consistent.

### 4. Check Multiple Event Types

Don't just look at PreToolUse - SubagentStart/Stop might be more appropriate.

### 5. Save Logs for Reference

```bash
./scripts/debug_hooks.sh stop > scenarios/planning_mode_flow.log
```

Build a library of event flow logs for common scenarios.

## Advanced: Comparing Scenarios

```bash
dir=$(bin/hooks-daemon scratch new compare --ttl 60m)

# Scenario A: Normal git commit
./scripts/debug_hooks.sh start "Normal git commit"
# git commit -m "message"
./scripts/debug_hooks.sh stop > "$dir/normal_commit.log"

# Scenario B: Git commit with pre-commit hook failure
./scripts/debug_hooks.sh start "Git commit with hook failure"
# git commit (fails pre-commit hook)
./scripts/debug_hooks.sh stop > "$dir/failed_commit.log"

# Compare
diff "$dir/normal_commit.log" "$dir/failed_commit.log"
```

Differences reveal when/how to detect failures and respond.

## Technical Details

### How It Works

1. **START**:

   - Enables DEBUG logging in config
   - Restarts daemon with DEBUG level
   - Injects `=== START BOUNDARY: message ===` via `log_marker` system action

2. **During Session**:

   - All hook events logged at DEBUG level
   - Full handler dispatch chains logged
   - Tool names, inputs, and results captured

3. **STOP**:

   - Injects `=== END BOUNDARY ===` marker
   - Retrieves all DEBUG logs from memory buffer
   - Filters to only logs between boundaries using awk
   - Restores INFO logging
   - Restarts daemon

### Log Format

```
TIMESTAMP [LEVEL] module: message

2026-01-27 04:37:27,189 [INFO] claude_code_hooks_daemon.daemon.server: === START BOUNDARY ===
2026-01-27 04:37:27,475 [DEBUG] claude_code_hooks_daemon.core.router: Routing PreToolUse event
```

### Limitations

- **Memory buffer**: Only last 1000 log entries kept (configurable in `MemoryLogHandler`)
- **Session duration**: Long sessions might exceed buffer, losing early logs
- **Daemon restart**: Restarts daemon at start/stop (brief interruption)

### Troubleshooting

**"Daemon socket not found"**

```bash
# Check daemon is running
./bin/hooks-daemon status
```

**"No logs in buffer"**

- Session was too short (daemon hadn't processed events yet)
- Daemon was restarted since events fired
- Try longer/more active test scenario

**"Coverage failure" when running tests**

```bash
# Debug script doesn't affect coverage
# This is expected if you only ran log_marker tests
./scripts/qa/run_tests.sh  # Run full test suite
```

## Integration with Handler Development

See [HANDLER_DEVELOPMENT.md](./HANDLER_DEVELOPMENT.md) for full handler creation guide.

**Recommended workflow:**

1. Identify scenario (e.g., "enforce TDD")
2. **Debug the scenario** (this doc)
3. Analyse event flow
4. Write tests (TDD)
5. Implement handler
6. **Debug the handler** to verify it intercepts correctly
7. Iterate

## Related Documentation

- [HANDLER_DEVELOPMENT.md](./HANDLER_DEVELOPMENT.md) - Complete handler creation guide
- [ARCHITECTURE.md](./ARCHITECTURE.md) - System design and event flow
- [../README.md](../README.md) - Installation and usage

## Contributing Debug Scenarios

If you capture useful event flow logs for common scenarios, please contribute them:

1. Create `CLAUDE/DEBUG_SCENARIOS/` directory
2. Save logs: `scenario_name.log`
3. Add README explaining scenario
4. Submit PR

Example scenarios to capture:

- Planning mode (enter/exit)
- Git workflows (commit, push, rebase)
- Test execution patterns
- File editing chains (Edit → Format → Lint → Test)
- Error recovery (failed commands, retries)
- Subagent spawning (different agent types)
