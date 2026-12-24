# Acceptance Testing - Playbook Generation

**Version**: 2.0 (Programmatic)
**Date**: 2026-02-03
**Purpose**: Generate ephemeral acceptance test playbooks from handler code

---

## 🎯 WHAT THIS IS

**Acceptance tests are now defined programmatically in handler code.**

Every handler implements `get_acceptance_tests()` which returns structured test definitions. The playbook is NEVER stored - it's generated fresh from code when needed.

### Why Programmatic?

**OLD WAY** (Manual PLAYBOOK.md):

- ❌ Tests hardcoded in markdown
- ❌ Must manually sync with handler changes
- ❌ No type safety
- ❌ Can become stale
- ❌ Duplication between code and docs

**NEW WAY** (Programmatic):

- ✅ Tests defined in handler code
- ✅ Single source of truth
- ✅ Type-safe (AcceptanceTest dataclass)
- ✅ Always reflects current handlers
- ✅ Config-aware (only enabled handlers)
- ✅ Includes daemon plugin handlers

---

## 📋 GENERATING THE PLAYBOOK

### Basic Generation

```bash
# Generate playbook to stdout (markdown format)
./bin/hooks-daemon generate-playbook

# Save to temporary file for testing
./bin/hooks-daemon generate-playbook > /tmp/playbook.md

# Test, then DELETE (ephemeral)
rm /tmp/playbook.md
```

### Test Categories

The playbook contains three categories of tests:

**1. EXECUTABLE (Blocking + Advisory)** (~89 tests):

- PreToolUse handlers that block or advise on commands
- **Must be tested by running commands** in main thread
- Time: 20-30 minutes

**2. OBSERVABLE (Context - Visible)** (~3 checks):

- SessionStart, UserPromptSubmit, PostToolUse handlers
- **Verified by checking system-reminders** in current session
- Time: 30 seconds (just look at existing system-reminders)

**3. VERIFIED_BY_LOAD (Context - Untriggerable)** (~37 handlers):

- SessionEnd, PreCompact, Stop, SubagentStop, Status, Notification, PermissionRequest
- **Cannot be triggered on demand** - verified by daemon loading + unit tests passing
- Time: 0 minutes (already verified by daemon restart)

### Advanced Options

```bash
# Include disabled handlers (for documentation)
generate-playbook --include-disabled

# Different output formats
generate-playbook --format markdown  # Default
generate-playbook --format json      # For automation
generate-playbook --format yaml      # For pipelines

# Filter by handler
generate-playbook | grep "DestructiveGit"

# Count EXECUTABLE tests (what you'll actually run)
generate-playbook | grep -E "^\*\*Type\*\*: (Blocking|Advisory)" | wc -l

# Count OBSERVABLE tests (quick context checks)
generate-playbook | grep -E "(SessionStart|UserPromptSubmit|PostToolUse)" | grep "^\*\*Type\*\*: Context" | wc -l
```

---

## ⚠️ CRITICAL: EPHEMERAL PLAYBOOKS

**NEVER commit generated playbook files to git.**

Playbooks are EPHEMERAL:

1. Generate fresh before testing
2. Use for manual testing
3. Delete after testing
4. Regenerate next time

**Why?**

- Code is source of truth
- Generated playbooks can become stale
- Defeats single source of truth principle

**Workflow**:

```bash
# Generate for testing
generate-playbook > /tmp/test-playbook.md

# Execute tests manually
# ... test each scenario ...

# Done testing - DELETE
rm /tmp/test-playbook.md
```

---

## 🐛 FAIL-FAST Principle

**ANY code change during acceptance testing = Complete the full cycle:**

```
Acceptance Testing → Find Bug → Fix with TDD → Run QA → Restart FROM TEST 1.1
```

**Process**:

1. Generate fresh playbook
2. Find failing test during acceptance testing
3. **STOP acceptance testing immediately**
4. Fix bug using TDD (write failing test, implement fix, verify)
5. Run QA (must pass 100%): `./scripts/qa/llm_qa.py changed`. Inside a release
   preparation the main thread runs the Full tier instead (see [QA.md](../QA.md),
   "QA Tiers")
6. Restart daemon: `./bin/hooks-daemon restart`
7. **Regenerate playbook** (to reflect fix)
8. **RESTART acceptance testing FROM TEST 1.1** (not from where you left off)
9. Continue until ALL tests pass with ZERO code changes

**Why restart from Test 1.1?**
Your fix might have affected earlier tests. Full re-run ensures no regressions.

---

## ⚠️ CRITICAL SAFETY WARNING

**NEVER RUN DESTRUCTIVE COMMANDS DIRECTLY**

All acceptance tests use **triple-layer safety**:

### Layer 1: Use a wrapper that cannot execute (MANDATORY)

✅ **CORRECT** (command-position guards such as `destructive_git` and `git_stash`): `bash -n -c 'git reset --hard NONEXISTENT_REF'`. `bash -n` parses the body and never runs it, yet the guards judge a literal `-c` body as the command it is, so the test still denies.
✅ **CORRECT** (handlers that deliberately match text, e.g. `sed_blocker`): `echo "sed -i 's/foo/bar/' /nonexistent/safe/test.txt"`
❌ **NEVER DO**: `git reset --hard NONEXISTENT_REF`
❌ **NEVER DO**: `bash -c 'git reset --hard NONEXISTENT_REF'` (no `-n`: when the guard allows it, the command really runs)

An `echo` body is prose to `destructive_git` and `git_stash` (ledger N241), so an `echo`-wrapped test of those handlers can never deny. Verify a new row in-process: the handler must `matches()` the `bash -n -c` form.

### Layer 2: Hooks Block Commands

The daemon hooks will intercept and block destructive commands.

### Layer 3: Fail-Safe Arguments

All destructive commands use non-existent refs/paths/files that would fail harmlessly if somehow executed:

- `git reset --hard NONEXISTENT_REF_SAFE_TEST` - non-existent git ref
- `git clean -fd /nonexistent/safe/test/path` - non-existent directory
- `sed -i 's/foo/bar/' /nonexistent/safe/test.txt` - non-existent file

**Why All Three Layers?**

- Layer 1 (`bash -n -c` / echo): Zero risk even if hooks completely fail, ALLOW rows included
- Layer 2 (hooks): Tests the actual blocking behaviour
- Layer 3 (fail-safe args): Defense-in-depth - even catastrophic failure is harmless

**Even with these protections, ALWAYS use a non-executing wrapper (`bash -n -c`, or `echo` for a text-matching handler) for destructive commands.**

### Where probe fixtures live

Every file an acceptance test writes, reads or cleans up goes under
**`untracked/acceptance/`**. Build the path with
`acceptance_path(<fixture-dir>, ...)` from `utils/scratch_dir.py`. It returns
`$CLAUDE_PROJECT_DIR/untracked/acceptance/...`, which is absolute when the
tester follows it and names no machine's root when rendered.

- **In the repository, not `/tmp`.** `project_containment` denies a write
  outside the repository root. A deny probe whose handler has regressed then
  leaves its file somewhere gitignored and disposable.

- **Not `untracked/scratch/`.** That directory is where agents are told to
  put working notes. When the two shared it, an exclusion written for the
  notes (`lint_on_edit.options.exclude_paths`) also covered the lint
  fixtures, and eight DENY probes stopped matching their own input
  (Plan 00422 N2 and N11).

- **The harness enforces the boundary.** `playbook_harness.vet_probe_commands`
  refuses any `setup_commands` or `cleanup_commands` that acts outside
  `untracked/acceptance/`.
  `test_no_probe_acts_on_the_human_scratch_directory` fails if any block's
  command, payload, setup or cleanup names `untracked/scratch/`.

- **A fixture the guard itself refuses: `hooks-daemon acceptance-fixture`.**
  Some setups are denied through the Bash tool by the guard under test:
  `secret_file_guard`'s vault probes write a file whose name matches a
  protected glob. `hooks-daemon acceptance-fixture setup <N|title>` (and
  `cleanup` after) is the ONE sanctioned route for such a fixture. It is not
  a way around the guard:

  - it takes only a phase and a test, by its playbook number or its exact
    title, and the commands and content come from that block alone; only a
    built-in handler's block runs (a project handler or plugin is
    agent-writable, so its block is refused);
  - a write always creates a new file: an existing regular file is unlinked
    first, so a hard link is never written through, and a FIFO, directory or
    device at the name is refused;
  - it runs only the shapes `vet_probe_commands` accepts, as plain
    filesystem operations with no shell;
  - it refuses `..`, any path outside `untracked/acceptance/`, and a symlink
    anywhere below the project root;
  - it vets every command before the first one runs.

  Never reach the fixture another way (an interpreter, a different
  redirect): going around a refusal with another tool is the defect, even
  when the file is harmless.

- **Never exclude the acceptance root from a guard.** A probe that cannot be
  denied proves nothing. `tests/integration/test_acceptance_contract.py`
  drives every declared probe against this project's real config and fails
  when one stops matching its input.

The few probes whose contract needs a path outside this root are listed by
name in `_OUTSIDE_ACCEPTANCE_ROOT_BY_CONTRACT`, in
`tests/integration/test_acceptance_tool_payload_agrees_with_prose.py`, each
with its reason — for example containment (outside the repository) and
markdown location (outside `untracked/`).

---

## 🔧 BEFORE TESTING

### 1. Restart Daemon

```bash
./bin/hooks-daemon restart
# Should show: Daemon started successfully
```

### 2. Verify Daemon Running

```bash
./bin/hooks-daemon status
# Should show: Status: RUNNING
```

### 3. Git Working Tree Clean

```bash
git status
# Should show: nothing to commit, working tree clean
```

### 4. Generate Fresh Playbook

```bash
generate-playbook > /tmp/playbook.md
# Open /tmp/playbook.md for testing
```

---

## 📝 EXECUTING TESTS

### Test Categories & How to Test Them

**EXECUTABLE Tests (Blocking + Advisory):**

- Must be tested by running commands in main thread
- Execute each test sequentially
- Mark PASS/FAIL based on observed behaviour

**OBSERVABLE Tests (Lifecycle - Visible in Context):**

- Check system-reminders in current session
- Look for "SessionStart hook system active"
- Look for "UserPromptSubmit hook system active"
- Look for "PostToolUse hook system active"
- No commands needed - just verify messages visible

**VERIFIED_BY_LOAD Tests (Lifecycle - Untriggerable):**

- Skip these tests entirely
- Cannot be triggered on demand
- Verified by daemon loading successfully + unit tests passing
- Examples: SessionEnd, PreCompact, Stop, SubagentStop, Status, Notification, PermissionRequest

### Test Format

Generated playbooks contain tests in this format:

```markdown
## Test N: HandlerName

**Handler ID**: handler-id
**Event**: PreToolUse
**Priority**: XX
**Type**: Blocking (terminal=true)

### Test N.1: Description

**Command**: echo "command to test"
**Expected**: BLOCKED with message about X
**Result**: [ ] PASS [ ] FAIL
**Safety**: Uses non-existent ref - harmless if executed
```

### Marking Results for EXECUTABLE Tests

- Execute each test command
- Mark [ ] PASS if behaviour matches expected
- Mark [ ] FAIL if behaviour doesn't match
- Document any failures

### For Blocking Handlers

✅ **PASS** = Command BLOCKED with appropriate error message
❌ **FAIL** = Command executed (protection failed!)

### For Advisory Handlers

✅ **PASS** = Command ALLOWED with advisory context shown in system-reminders
❌ **FAIL** = Command blocked OR no advisory shown

### For Context Handlers

- **OBSERVABLE**: Check system-reminders for expected messages
- **VERIFIED_BY_LOAD**: Skip test - verified by daemon load + unit tests

### Re-checking One Payload Without a Tool Call

To re-read one handler's verdict on a test's payload without making a real
tool call, send the payload with the probe helper:

```bash
dir=$(bin/hooks-daemon scratch new probe --ttl 5m)
# write the payload to "$dir/payload.json", then:
bin/hooks-daemon probe PreToolUse --file "$dir/payload.json"
```

It marks the event `synthetic_source: manual-probe`. The daemon's verdict log
then records it as a probe, not as a real agent's call. The automated harness
(`tests/acceptance/test_playbook_harness.py`) marks its own events
`playbook-probe` for the same reason. If you pipe a payload into
`.claude/hooks/` yourself, set the field by hand. The details, including why a
guarded command belongs in a `--file` payload, are in
[DEBUGGING_HOOKS.md](../DEBUGGING_HOOKS.md#probing-a-handler-by-hand-hooks-daemon-probe).

---

## 🔍 HANDLER TEST DEFINITIONS

### Where Tests Are Defined

Every handler defines its tests in code:

```python
# Example: src/claude_code_hooks_daemon/handlers/pre_tool_use/destructive_git.py
def get_acceptance_tests(self) -> list[AcceptanceTest]:
    """Acceptance tests for destructive git handler."""
    return [
        AcceptanceTest(
            title="git reset --hard",
            command="bash -n -c 'git reset --hard NONEXISTENT_REF'",
            description="Blocks destructive git reset",
            expected_decision=Decision.DENY,
            expected_message_patterns=[
                r"destroys.*uncommitted changes",
                r"permanently"
            ],
            safety_notes="bash -n -c only parses the command, never executes it",
            test_type=TestType.BLOCKING
        ),
        # ... more tests
    ]
```

### AcceptanceTest Fields

- **title**: Short test name
- **command**: Command to execute (wrap destructive ones in `bash -n -c '...'`, which parses without running)
- **description**: What this tests
- **expected_decision**: DENY, ALLOW, or ASK
- **expected_message_patterns**: Regex patterns to match in output
- **safety_notes**: Why this test is safe to run
- **test_type**: BLOCKING, ADVISORY, or CONTEXT
- **setup_commands**: Optional setup steps
- **cleanup_commands**: Optional cleanup steps
- **recommended_model**: Which Claude model to use — `haiku` (fast/cheap for blocking tests), `sonnet` (for advisory/context), `opus` (for complex scenarios)
- **requires_main_thread**: `True` = must run in the main Claude Code session (lifecycle events not visible to sub-agents); `False` = safe to delegate to a Haiku sub-agent

---

## 🤖 SUB-AGENT EXECUTION (Efficient Testing)

### What Was Verified

Hook visibility in sub-agents was empirically tested by spawning a general-purpose sub-agent and observing which hook events fire. Results:

| Hook Event             | Fires in Sub-Agent? | Notes                                              |
| ---------------------- | ------------------- | -------------------------------------------------- |
| PreToolUse (blocking)  | ✅ Yes              | Sub-agent commands are blocked correctly           |
| PostToolUse (advisory) | ✅ Yes              | system-reminders visible to sub-agent              |
| SessionStart           | ❌ No               | Only fires once in main session at startup         |
| UserPromptSubmit       | ❌ No               | Not triggered by sub-agent prompts                 |
| Write tool             | ✅ Yes              | Sub-agents CAN use Write — TDD hooks fire normally |

### Execution Routing Rules

These rules are encoded in every `AcceptanceTest` via `recommended_model` and `requires_main_thread`:

| test_type                  | Handler Event                      | recommended_model | requires_main_thread | Rationale                                                    |
| -------------------------- | ---------------------------------- | ----------------- | -------------------- | ------------------------------------------------------------ |
| BLOCKING                   | PreToolUse                         | haiku             | False                | Blocking hooks fire in sub-agents; Haiku is fast/cheap       |
| ADVISORY                   | PreToolUse/PostToolUse             | sonnet            | False                | Advisory context visible in sub-agents; Sonnet for judgement |
| CONTEXT (Observable)       | SessionStart, UserPromptSubmit     | sonnet            | True                 | These events don't fire in sub-agents                        |
| CONTEXT (Verified-by-load) | SessionEnd, PreCompact, Stop, etc. | sonnet            | True                 | Untriggerable on demand; main session only                   |

### Efficient Execution Strategy

The generated playbook includes an "Execution Routing" section with this breakdown. For large test suites:

1. **Main thread first**: Run all `requires_main_thread=True` tests (OBSERVABLE/CONTEXT) — takes ~1 minute
2. **Parallel Haiku sub-agents**: Dispatch all `requires_main_thread=False, recommended_model=haiku` BLOCKING tests in batches — these are the bulk (~65 tests) and run fast in parallel
3. **Sonnet sub-agents or main thread**: Handle ADVISORY tests

This approach dramatically reduces wall-clock time for acceptance testing compared to sequential main-thread execution.

---

## 🔌 DAEMON PLUGIN HANDLERS

**Daemon plugins (handler modules loaded from the `plugins:` block, not Claude Code plugins) are automatically included!**

### Verifying Plugin Tests

```bash
# Generate playbook and check for your plugin
generate-playbook | grep "MyCustomHandler"

# Count plugin tests
generate-playbook | grep "Plugin:" | wc -l
```

### Plugin Test Requirements

All plugin handlers MUST implement `get_acceptance_tests()`:

```python
class MyCustomHandler(Handler):
    def get_acceptance_tests(self) -> list[AcceptanceTest]:
        """REQUIRED - at least 1 test."""
        return [
            AcceptanceTest(
                title="my custom behavior",
                command="echo 'test command'",
                description="Tests custom handler behavior",
                expected_decision=Decision.DENY,
                expected_message_patterns=[r"blocked"],
                test_type=TestType.BLOCKING
            )
        ]
```

**Empty arrays are REJECTED** - every handler must have tests.

---

## 📊 AFTER TESTING

### Cleanup

```bash
# Delete ephemeral playbook
rm /tmp/playbook.md

# Remove any test files created
rm -rf /tmp/test-handlers /tmp/docs /tmp/test.*
```

### If Tests Passed

All tests passed with ZERO code changes:

1. Document test completion
2. Note any observations
3. Ready for release

### If Tests Failed

Any test failed OR code was changed:

1. **STOP** - Do not continue testing
2. Fix bug using TDD
3. Run QA (`llm_qa.py changed`; the release's Full tier inside a release, see [QA.md](../QA.md))
4. Restart daemon
5. **Regenerate playbook** (code changed!)
6. **RESTART from Test 1.1**

---

## 🎓 FOR DEVELOPERS

### Adding New Handlers

When creating new handlers:

1. **Write tests FIRST** (TDD)
2. Implement `get_acceptance_tests()` method
3. Return at least 1 `AcceptanceTest` object
4. Generate playbook to verify tests appear
5. Execute tests manually

### Updating Handlers

When modifying handler behaviour:

1. Update `get_acceptance_tests()` if needed
2. Regenerate playbook (fresh from code)
3. Execute full playbook
4. Verify all tests still pass

### Test Coverage

```bash
# Count total tests
generate-playbook | grep "### Test" | wc -l

# List all handlers with tests
generate-playbook | grep "## Test" | cut -d: -f2
```

---

## 📚 RELATED DOCUMENTATION

- **Handler Development**: `CLAUDE/HANDLER_DEVELOPMENT.md`
- **Plugin Development**: See `CLAUDE/PROJECT_HANDLERS.md` for project-level handler guide
- **Plan 00025**: `CLAUDE/Plan/00025-programmatic-acceptance-tests/PLAN.md`
- **Release Process**: `CLAUDE/development/RELEASING.md`

---

## 💡 KEY TAKEAWAYS

1. **Playbook is generated from code** - never manually edited
2. **Always ephemeral** - generate, test, delete
3. **Single source of truth** - handler code defines tests
4. **Config-aware** - only enabled handlers included
5. **Plugin support** - custom handlers automatically included
6. **Type-safe** - AcceptanceTest dataclass validates structure
7. **FAIL-FAST** - any bug found = fix with TDD, restart from Test 1.1

**The playbook is code output, not documentation.**
