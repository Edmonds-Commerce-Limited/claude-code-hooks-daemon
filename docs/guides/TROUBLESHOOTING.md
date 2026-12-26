# Troubleshooting Guide

Practical solutions for common issues with the Claude Code Hooks Daemon. Work through these sections to diagnose and fix problems.

> **Run every command below from your PROJECT ROOT.** `.claude/hooks-daemon/bin/hooks-daemon`
> is relative to it and resolves to nothing from anywhere else (`exit 127`). The
> wrapper finds the daemon's virtualenv for you — you never need to locate a
> Python interpreter yourself.

---

## 1. Quick Health Check

Run these commands to get a snapshot of your daemon's health:

```bash
# Check if the daemon is running
.claude/hooks-daemon/bin/hooks-daemon status

# View recent logs
.claude/hooks-daemon/bin/hooks-daemon logs

# Check loaded handlers
.claude/hooks-daemon/bin/hooks-daemon handlers

# Validate your configuration
.claude/hooks-daemon/bin/hooks-daemon config-validate
```

**Expected healthy output from `status`:**

```
Daemon: RUNNING
PID: 12345
Socket: /path/to/project/.claude/hooks-daemon/untracked/daemon-hostname.sock (exists)
```

If status shows the daemon is not running, see [Daemon Won't Start](#2-daemon-wont-start).

If status shows running but hooks are not working, see [Hooks Not Firing](#3-hooks-not-firing).

---

## 2. Daemon Won't Start

### Symptom: "Daemon not proven started", "Daemon failed to start" or status shows NOT RUNNING

**Step 1: Check for an existing daemon process**

```bash
.claude/hooks-daemon/bin/hooks-daemon status
```

If a stale PID file exists from a crashed daemon, stop it first:

```bash
.claude/hooks-daemon/bin/hooks-daemon stop
.claude/hooks-daemon/bin/hooks-daemon start
```

**Step 2: Check for configuration errors**

```bash
.claude/hooks-daemon/bin/hooks-daemon config-validate
```

If validation fails, fix the errors in `.claude/hooks-daemon.yaml`. Common YAML issues:

- Incorrect indentation (YAML uses spaces, not tabs)
- Missing colons after keys
- Boolean values must be `true`/`false` (not `yes`/`no`)

**Step 3: Check Python version**

The daemon requires Python 3.11 or later:

```bash
python --version

# Which Python the daemon's own venv was built with (and where it lives):
.claude/hooks-daemon/bin/hooks-daemon list-venvs
# The fingerprint encodes the minor version, e.g. "...-py311-..." = Python 3.11
```

If your Python version is too old, install a newer version and reinstall the daemon.

**Step 4: Check for a stale socket file**

If the daemon crashed, the socket file may still exist:

```bash
ls -la .claude/hooks-daemon/untracked/daemon-*.sock
```

Remove the stale socket and restart:

```bash
rm .claude/hooks-daemon/untracked/daemon-*.sock
.claude/hooks-daemon/bin/hooks-daemon start
```

**Step 5: Check logs for startup errors**

```bash
.claude/hooks-daemon/bin/hooks-daemon logs
```

Look for import errors, missing dependencies, or configuration issues in the log output.

**Step 6: Repair the virtual environment**

If the venv is corrupted (e.g., after a Python upgrade):

```bash
.claude/hooks-daemon/bin/hooks-daemon repair
```

This runs `uv sync` to rebuild the virtual environment. It works even when no
venv exists yet for this project path: it builds one first, then repairs.

### Symptom: "clone present, venv missing for this project path"

The daemon clone is there, but no venv serves this checkout's path. The usual
cause is opening a bind-mounted project from a second view (host vs
container): the views share the clone, and each needs its own venv.

The hook message says what the daemon did about it:

| The message says                                                 | What it means                                                                | What to do                                                                                                                 |
| ---------------------------------------------------------------- | ---------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------- |
| A BUILD HAS STARTED / ALREADY RUNNING                            | This path's venv is being built in the background; its log and pid are named | Nothing. The next hook after it finishes starts the daemon. A build past its bound (15 min) is stopped and reported failed |
| THE LAST AUTOMATIC BUILD FAILED                                  | The build failed or timed out. It is not retried until its inputs change     | Read the named log, fix the cause, then run `.claude/hooks-daemon/bin/hooks-daemon repair`                                 |
| NOT built automatically, with a list of conditions               | A condition for a safe build does not hold. Nothing was changed              | Fix each listed condition (for example, install `uv`). The next hook builds the venv, or run `repair`                      |
| switched off (`HOOKS_DAEMON_SKIP_VENV_BOOTSTRAP=1` or `CI=true`) | Automatic builds are disabled here by the named setting                      | Run `repair`: an explicit repair builds regardless                                                                         |

The detail (the build's bound, lock and retry rules) is in
[CLAUDE/SELF_INSTALL.md](../../CLAUDE/SELF_INSTALL.md), "What rebuilds a venv,
and when".

Do not use `install --force` for this state. It re-clones the whole daemon
directory, which is not needed here.

### Symptom: status says NOT RUNNING, but hooks are clearly working

This is normal, not a fault. The daemon starts on the first hook call and shuts
itself down after an idle period (default 10 minutes), so a status check made
some time after your last tool call finds nothing running — and the next tool
call starts it again.

To see it running, check immediately after a hook fires:

```bash
.claude/hooks-daemon/bin/hooks-daemon probe PreToolUse --json '{"tool_name":"Bash","tool_input":{"command":"echo test"}}' && \
.claude/hooks-daemon/bin/hooks-daemon status
```

The `probe` command sends one test payload through your hook and prints the
decision. It marks the payload `"synthetic_source": "manual-probe"`, so the
daemon's verdict log does not count it as a real tool call. `--only <handler>`
runs that one handler instead of the whole chain. To pipe the payload
yourself, set the field by hand:

```bash
echo '{"tool_name":"Bash","tool_input":{"command":"echo test"},"synthetic_source":"manual-probe"}' | bash .claude/hooks/pre-tool-use
```

If the restart delay is what bothers you rather than the status line, raise
`daemon.idle_timeout_seconds` — see Performance Issues below.

---

## 3. Hooks Not Firing

### Symptom: Claude Code runs normally but handlers never trigger

**Step 1: Verify the daemon is running**

```bash
.claude/hooks-daemon/bin/hooks-daemon status
```

If not running, start it:

```bash
.claude/hooks-daemon/bin/hooks-daemon start
```

**Step 2: Verify hook scripts are installed**

Check that Claude Code's `.claude/settings.json` contains hook script entries pointing to the daemon:

```bash
cat .claude/settings.json | python -m json.tool
```

Look for a `hooks` section with entries for the event types you expect. Each hook should point to a script that communicates with the daemon socket.

If hook scripts are missing, reinstall the daemon. The installer sets up both the daemon and the hook scripts in `.claude/settings.json`.

**Step 3: Verify the socket path matches**

The hook scripts must connect to the same socket the daemon is listening on:

```bash
# Check what socket the daemon is using
.claude/hooks-daemon/bin/hooks-daemon status
# Look for the "Socket:" line

# Check what socket the hook scripts expect
cat .claude/hooks-daemon/hooks/*.sh | head -20
# Look for SOCKET_PATH or similar variable
```

If the paths do not match, restart the daemon or reinstall the hook scripts.

**Step 4: Check the daemon log for incoming requests**

```bash
.claude/hooks-daemon/bin/hooks-daemon logs
```

If the daemon is receiving requests, you will see log lines like:

```
Routing PreToolUse event to chain with 17 handlers
```

If there are no request logs, the hook scripts are not reaching the daemon.

**Step 5: Test the socket manually**

Check that the socket file exists and is accessible:

```bash
ls -la .claude/hooks-daemon/untracked/daemon-*.sock
```

If the socket file does not exist, the daemon is not running or started with a different socket path.

---

## 4. Handler Not Triggering

### Symptom: Daemon is running, hooks fire, but a specific handler does not activate

**Step 1: Verify the handler is enabled**

```bash
.claude/hooks-daemon/bin/hooks-daemon config
```

Check that the handler appears in the output and is `enabled: true`. If it is missing or disabled, add or enable it in `.claude/hooks-daemon.yaml`:

```yaml
handlers:
  pre_tool_use:
    handler_name:
      enabled: true
      priority: 10
```

**Step 2: Verify the handler is loaded**

```bash
.claude/hooks-daemon/bin/hooks-daemon handlers
```

This lists all registered handlers. If your handler does not appear, the daemon may need a restart to pick up config changes:

```bash
.claude/hooks-daemon/bin/hooks-daemon restart
```

**Step 3: Check handler priority ordering**

Handlers run in priority order. A higher-priority (lower number) blocking handler may be intercepting the event before your handler runs. Check the handler list output for handlers that run before yours on the same event type.

**Step 4: Check the matches() logic**

The handler's `matches()` method determines whether it activates. Common reasons a handler does not match:

- **Wrong tool name:** The handler checks for `Bash` but the event is `Write`
- **Pattern mismatch:** The regex does not match the actual command
- **File extension filter:** The handler only checks `.py` files but the file is `.ts`
- **Directory filter:** The handler skips certain directories

Enable DEBUG logging to see exactly which handlers match:

```bash
# In .claude/hooks-daemon.yaml, set:
# daemon:
#   log_level: DEBUG

.claude/hooks-daemon/bin/hooks-daemon restart
# Trigger the event, then check logs:
.claude/hooks-daemon/bin/hooks-daemon logs
```

Look for log lines showing which handlers matched or did not match.

**Step 5: Restart the daemon after config changes**

The daemon loads configuration at startup. Any changes to `.claude/hooks-daemon.yaml` require a restart:

```bash
.claude/hooks-daemon/bin/hooks-daemon restart
```

---

## 5. Handler Blocking Too Much (False Positives)

### Symptom: A handler blocks legitimate operations

**Option 1: Disable the handler**

If you do not need the handler at all:

```yaml
handlers:
  pre_tool_use:
    handler_name:
      enabled: false
```

Then restart the daemon:

```bash
.claude/hooks-daemon/bin/hooks-daemon restart
```

**Option 2: Check handler options**

Some handlers have configurable options that affect their behaviour (e.g. switching from blocking to advisory mode). For the full list of per-handler options, values, and config examples, see **[Handler Reference](HANDLER_REFERENCE.md)**.

**Option 3: Adjust handler priority**

If a handler needs to run after another handler that provides context, adjust its priority:

```yaml
handlers:
  pre_tool_use:
    handler_name:
      enabled: true
      priority: 55  # Higher number = runs later
```

**Option 4: Check if the command can be rephrased**

Blocking handlers usually suggest safe alternatives in their error messages. Read the block message carefully for recommended alternatives.

### Symptom: a command got past a handler (a bypass)

The daemon is a guardrail for a careless agent, not armour against one trying to defeat it, and it makes no claim to stop prompt injection. A command whose text the daemon cannot see at call time (`eval`, `bash -c "$VAR"`) or a shape built only to defeat a parser is a known limit. A bypass through an ordinary respelling (`git -C`, quoting, a literal `bash -c '…'`) is a defect: see [BUG_REPORTING.md](../../BUG_REPORTING.md) and [Guardrails, not armour](../../README.md#guardrails-not-armour). For an agent you do not trust, add real isolation (container, VM, restricted user).

---

## 6. Performance Issues

### Symptom: Claude Code feels slow or handlers take too long

**Step 1: Check daemon response times**

```bash
.claude/hooks-daemon/bin/hooks-daemon logs
```

Look for request processing times. Normal handler dispatch should complete in under 10ms.

**Step 2: Reduce log verbosity**

DEBUG logging adds overhead. Set log level to INFO or WARNING for production use:

```yaml
daemon:
  log_level: INFO  # Options: DEBUG, INFO, WARNING, ERROR
```

```bash
.claude/hooks-daemon/bin/hooks-daemon restart
```

**Step 3: Disable unused handlers**

Each enabled handler adds a small amount of processing time. Disable handlers you do not use:

```yaml
handlers:
  pre_tool_use:
    british_english:
      enabled: false  # Disable if you don't need British English checks
    validate_sitemap:
      enabled: false  # Disable if you don't have sitemaps
```

**Step 4: Check idle timeout**

The daemon auto-shuts down after a period of inactivity (default: 600 seconds / 10 minutes). It restarts automatically when the next hook fires. If this restart delay bothers you, increase the timeout:

```yaml
daemon:
  idle_timeout_seconds: 3600  # 1 hour
```

**Step 5: Check daemon memory usage**

```bash
.claude/hooks-daemon/bin/hooks-daemon health
```

If memory usage is high, the daemon may have accumulated too many in-memory logs. A restart clears the log buffer:

```bash
.claude/hooks-daemon/bin/hooks-daemon restart
```

---

## 7. Log Files

### Where logs are stored

The daemon uses **in-memory logging** by default. Logs are not written to disk files but stored in a circular memory buffer (last 1000 entries).

### Viewing logs

```bash
# View all in-memory logs
.claude/hooks-daemon/bin/hooks-daemon logs
```

The daemon writes no log file. When the CLI itself is refused, a deny's cause
is still in `verdicts.jsonl` (its `cause` and `exc` fields), which a plain file
read can open.

### Log levels

| Level     | What it shows                                                  |
| --------- | -------------------------------------------------------------- |
| `DEBUG`   | Everything: handler matching, dispatch chains, request details |
| `INFO`    | Normal operations: startup, shutdown, handler blocks, warnings |
| `WARNING` | Issues that need attention but are not critical                |
| `ERROR`   | Failures that affect functionality                             |

### Changing log level

Edit `.claude/hooks-daemon.yaml`:

```yaml
daemon:
  log_level: DEBUG  # Temporarily increase for debugging
```

Then restart:

```bash
.claude/hooks-daemon/bin/hooks-daemon restart
```

Remember to set it back to `INFO` after debugging to avoid performance overhead.

### Log format

```
2026-01-27 04:37:27,189 [INFO] module.name: Log message here
```

Fields: timestamp, log level, module path, message.

---

## 8. Debug Mode

### Using DEBUG log level

For detailed insight into what the daemon is doing:

1. Set log level to DEBUG in your config:

```yaml
daemon:
  log_level: DEBUG
```

2. Restart the daemon:

```bash
.claude/hooks-daemon/bin/hooks-daemon restart
```

3. Trigger the action you want to debug (run a command in Claude Code).

4. Check the logs:

```bash
.claude/hooks-daemon/bin/hooks-daemon logs
```

5. Look for lines showing:

   - Which event type was routed
   - How many handlers were in the chain
   - Which handlers matched
   - What decision was made (allow/deny)
   - Processing time

6. Set log level back to INFO when done.

### Using the debug_hooks.sh script

For targeted debugging of specific scenarios:

```bash
# Start a debug session with a descriptive label
./scripts/debug_hooks.sh start "Testing git commit blocking"

# Perform the action in Claude Code that you want to debug

# Stop the session and view filtered logs
./scripts/debug_hooks.sh stop
```

This script:

- Temporarily enables DEBUG logging
- Injects boundary markers into the logs
- Filters to show only logs from your test session
- Saves the output to `/tmp/hook_debug_TIMESTAMP.log`
- Restores INFO logging when done

---

## 9. Configuration Issues

### YAML syntax errors

**Symptom:** Daemon fails to start with a configuration error.

Validate your configuration:

```bash
.claude/hooks-daemon/bin/hooks-daemon config-validate
```

Common YAML mistakes:

```yaml
# WRONG: tabs instead of spaces
handlers:
	pre_tool_use:    # Tab character - YAML requires spaces

# WRONG: missing space after colon
handlers:
  pre_tool_use:
    sed_blocker:
      enabled:true    # Needs space: enabled: true

# WRONG: incorrect boolean
handlers:
  pre_tool_use:
    sed_blocker:
      enabled: yes    # Must be true/false, not yes/no

# CORRECT:
handlers:
  pre_tool_use:
    sed_blocker:
      enabled: true
      priority: 10
```

### Missing handler in config

If a handler is not in your config file, it will not load. Use `init-config` to generate a template with all available handlers:

```bash
.claude/hooks-daemon/bin/hooks-daemon init-config
```

This generates a configuration file with all handlers listed. You can then copy the handler entries you need into your existing config.

### Comparing your config to the default

To see what differs between your config and the default:

```bash
.claude/hooks-daemon/bin/hooks-daemon config-diff
```

To merge new defaults into your existing config while preserving your customisations:

```bash
.claude/hooks-daemon/bin/hooks-daemon config-merge
```

### Version string

Your config file should have a version number at the top:

```yaml
version: "2.0"
```

If the version is missing or outdated, the daemon may report a configuration warning.

---

## 10. Common Error Messages

### "ERROR: Could not find .claude directory"

**Cause:** You are running the CLI from a directory that is not a project root (or subdirectory of one) with a `.claude` folder.

**Fix:** Navigate to your project root directory, or specify the project path:

```bash
cd /path/to/your/project
.claude/hooks-daemon/bin/hooks-daemon status
```

---

### "HOOKS DAEMON: NEEDS PROVISIONING" (a fresh clone)

**Cause:** You cloned a project that already uses the daemon. The hooks and config are tracked, but the daemon itself lives in the gitignored `.claude/hooks-daemon/`, which a clone does not carry, so no safety handler is running.

**Fix:** Provision the checkout from the project root. It builds exactly the version the project names, changes no tracked file, and needs no session restart:

```bash
bash .claude/provision.sh
```

## or `/hooks-daemon provision` in Claude Code. Do not run `install` here: it is for a project that does not use the daemon yet. By default the hooks only warn; set `daemon.unprovisioned_mode: block` in `.claude/hooks-daemon.yaml` to make them deny tool calls (except provision itself) until it is done.

### "HOOKS DAEMON: version drift" (the clone is not the version the project expects)

**Cause:** A pull changed `daemon.expected_version` in `.claude/hooks-daemon.yaml` (or the `.claude/HOOKS-DAEMON.md` header). The project was upgraded where it was committed, but the daemon clone under the gitignored `.claude/hooks-daemon/` is per-checkout, so it is still at the old version. A restart cannot fix this: it runs the version of the clone on disk. When the notice says **NEEDS A RESTART** instead, the clone is already at the expected version (another environment that shares the checkout may have synced it) and only the daemon process is old: run `.claude/hooks-daemon/bin/hooks-daemon restart`.

**Fix:** Sync the clone from the project root. It fetches the expected tag, stages it beside the running daemon, runs that release's pre-deploy gate there (read the listing and re-run with the `--skip-reading-confirmation=<digest>` it prints, if asked) and trial-builds its venv there. Only then does it stop the old daemon, switch the clone, rebuild the venv and start the new one. It refuses a modified clone, a foreign `origin` or a non-git directory without changing anything, restores the previous version if it fails, and writes no tracked file:

```bash
bash .claude/provision.sh
```

To move the whole project to another version instead, use `/hooks-daemon upgrade`.

For an UPGRADE the session start usually does this for you: the session-start hook starts `bash .claude/provision.sh --background` detached, and the running daemon keeps serving until the sync restarts it at the new version. When the notice says **BACKGROUND SYNC ... FAILED** or **STOPPED**, the previous version is still in place: run the command above by hand, which reports the same failure in full. The log is `.claude/hooks-daemon/untracked/background-sync/v<version>.log`. A downgrade is never synced in the background. Details: the `provision` skill page, "In the background, after a pull".

### "ERROR: hooks-daemon not installed at: /path/to/project"

**Cause:** The `.claude/hooks-daemon/` directory does not exist. The daemon has not been installed for this project. If the project already uses the daemon (a fresh clone), provision it as above instead of installing.

**Fix:** Provision it (fresh clone), or install the daemon following the Getting Started guide (a project that does not use it yet), or if this is the daemon's own repository, enable self-install mode:

```yaml
daemon:
  self_install_mode: true
```

---

### "Daemon already running (PID: XXXXX)"

**Cause:** A daemon instance is already running. This is not an error.

**Fix:** If you want to restart it:

```bash
.claude/hooks-daemon/bin/hooks-daemon restart
```

---

### "ERROR: Failed to communicate with daemon"

**Cause:** The daemon process exists but is not responding to socket connections. The socket file may be stale or the daemon may have hung.

**Fix:**

```bash
# Force stop and restart
.claude/hooks-daemon/bin/hooks-daemon stop
.claude/hooks-daemon/bin/hooks-daemon start
```

If that does not work, remove the socket and PID files manually:

```bash
rm .claude/hooks-daemon/untracked/daemon-*.sock
rm .claude/hooks-daemon/untracked/daemon-*.pid
.claude/hooks-daemon/bin/hooks-daemon start
```

---

### "ERROR: Invalid configuration in .claude/hooks-daemon.yaml"

**Cause:** The YAML configuration file has syntax errors or invalid values.

**Fix:** Run validation to see the specific errors:

```bash
.claude/hooks-daemon/bin/hooks-daemon config-validate
```

Fix the reported issues and try again. See [Configuration Issues](#9-configuration-issues) for common mistakes.

**A key the installed release does not know** ("Unknown field ..."): the config may be ahead of the release the project pins in `daemon.expected_version`, for example after a commit from a checkout with a newer daemon. The message then says so. To see it without a start:

```bash
.claude/hooks-daemon/bin/hooks-daemon config-pin-check
```

It names each key the pinned daemon does not start with (exit code 1), and changes nothing. Take these keys out, or upgrade the project's daemon, which moves `expected_version`. The guard `expected_version_commit_gate` refuses a commit that brings such a key in.

`stop` and `status` do not refuse an invalid config: they print it as a `WARNING:` and carry on, because they need only the project root.

---

### Upgrade fails: the old daemon will not stop

**Cause:** The project's `.claude/hooks-daemon.yaml` was written by a newer release and holds keys the installed release does not know (for example `branches.wip.creation_grace` or `claude_md.ownership` read by a v3.74.0 daemon). A release whose `stop` validates the whole config refuses it and exits without stopping anything, so `.claude/provision.sh` reports `the running daemon ... did not stop, so the clone was not switched` and puts the old version back. A fixed `provision.sh` stops the old daemon with the target release's own CLI, which knows the new keys. This section applies when that also fails, or when the provision script predates the fix.

**Fix:** take the new keys out for the length of one provision, then put them back:

1. Remove the keys the error names from `.claude/hooks-daemon.yaml` (keep a copy of the file).
2. Run `bash .claude/provision.sh`. The old daemon now stops and the clone switches to the release the config names.
3. Put the keys back (restore the copy) and restart: `.claude/hooks-daemon/bin/hooks-daemon restart`.

Do not kill the daemon process by hand: `stop` proves the process serves this project and is not a reused PID before it signals it.

---

### "No module named 'claude_code_hooks_daemon'"

**Cause:** Python cannot find the daemon package. The virtual environment may be broken or not activated.

**Fix:**

```bash
# Repair the venv
.claude/hooks-daemon/bin/hooks-daemon repair

# Or if the CLI itself fails, use the venv Python directly:
.claude/hooks-daemon/bin/hooks-daemon repair
```

If the error comes from the venv's own `bin/python` after a system Python upgrade, see [Interpreter changed under the venv](../../CLAUDE/SELF_INSTALL.md#interpreter-changed-under-the-venv).

---

### "Socket path too long"

**Cause:** Unix sockets have a path length limit (typically 108 characters). Your project path may be too deep.

**Fix:** Override the socket path with an environment variable:

```bash
export CLAUDE_HOOKS_SOCKET_PATH="/tmp/hooks-daemon.sock"
.claude/hooks-daemon/bin/hooks-daemon restart
```

Note: Using `/tmp` for the socket is less secure but resolves path length issues. The daemon automatically sanitises the hostname-based suffix to keep paths short.

---

### Handler-specific "BLOCKED" messages

When a handler blocks an operation, it provides an explanation and alternatives directly in the block message. Read the message carefully -- it tells you:

1. **What was blocked** and why
2. **Safe alternatives** to achieve the same goal
3. **How to proceed** if the operation is truly necessary

If you believe the block is incorrect, see [Handler Blocking Too Much](#5-handler-blocking-too-much-false-positives).

### Code Mode: a daemon command fails in a folder it was not meant for

With Code Mode on (`CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1`), the shell of the REPL tool keeps its working directory from one command to the next. After a `cd` in one call, a later `bin/hooks-daemon ...` runs in that folder and is not found, or answers for another checkout, such as a linked worktree. Name the folder in the command itself:

```bash
cd /path/to/project && .claude/hooks-daemon/bin/hooks-daemon status
```

Claude Code also limits how many hook messages it shows for one script. In a script with many tool calls the later advice of the daemon may not appear. A refusal still stops the call it is about. Split a long script when you need to see every note.

### Recovery: conflict markers in hook files (a session that blocks every prompt)

**Symptoms**

- Hooks fail with `syntax error near unexpected token '<<<'` (PostToolUse, PostToolBatch, UserPromptSubmit and others).
- Claude Code or the status line reports `settings.json is not valid JSON`.
- The session blocks every prompt, so you cannot ask Claude to fix it.

**Why it happens.** A merge, rebase or stash pop that conflicts on a file the daemon owns (a hook stub in `.claude/hooks/`, `.claude/init.sh` or `.claude/settings.json`) writes `<<<<<<<` markers into it. A bash script that hits a marker fails to parse and exits 2, and Claude Code reads a hook's exit 2 as **block**. So every event is blocked instead of failing open. Stubs now skip a broken `init.sh` and say so (exit 0), but a stub that itself holds markers cannot run at all, and neither can a broken `settings.json`.

**Recover from a terminal.** You need no Claude session and no running daemon. Run these from the project root.

1. See what is conflicted:

   ```bash
   git status
   ```

2. Resolve the conflicted files. For daemon-owned files (`.claude/hooks/*`, `.claude/init.sh`) keep the **newer** side; step 3 regenerates them anyway. During a **rebase** the sides are inverted: `ours` is the branch you are rebasing onto and `theirs` is your own commit being replayed. During a merge `ours` is your current branch. Do not trust the word; check which side has the newer daemon version.

3. Restore the stubs and `init.sh` from the installed templates and check everything. It reports each file `OK` or `BROKEN`, exits non-zero while anything is still broken, and `--check` reports without writing:

   ```bash
   .claude/hooks-daemon/bin/hooks-daemon repair-install --check
   .claude/hooks-daemon/bin/hooks-daemon repair-install
   ```

4. `settings.json` is project-owned, so it is only checked, never rewritten, and a file with conflict markers is never touched. Resolve it **by hand**, keeping both sides' entries, then add `--reconcile-settings` if daemon registrations are missing (it never runs without that flag):

   ```bash
   .claude/hooks-daemon/bin/hooks-daemon repair-install --reconcile-settings
   ```

5. Verify yourself if you want to: `bash -n .claude/hooks/pre-tool-use` and `bash -n .claude/init.sh` print nothing when a script parses; `python3 -m json.tool .claude/settings.json` does the same for settings.

6. Finish the operation: `git add` the resolved files, then `git rebase --continue` (or `git commit` for a merge), and `git stash drop` only after a stash pop.

7. Resume the session with `claude --resume`.

If `repair-install` itself cannot start because the daemon's virtualenv is missing, run `.claude/hooks-daemon/bin/hooks-daemon repair` first.

**What now prevents it.** Install and upgrade write a managed block into the project `.gitattributes` that sets `-merge` for `.claude/hooks/**` and `.claude/init.sh`. A conflict on those files then keeps your side intact with no markers (git still reports the conflict), so the file still parses. `settings.json` is not covered, because it holds project-owned entries that `-merge` would silently drop. Commit the `.gitattributes`.

---

## 11. Getting Help

### Check your daemon version

```bash
.claude/hooks-daemon/bin/hooks-daemon release-notes
```

With no flags this prints the notes for the version you have installed, and its
first heading names that version. There is no `--version` flag, and `status`
reports the daemon's runtime state rather than its version.

### Gather debug information

For your own diagnosis. **This output is not what you file** — see Reporting
issues below:

```bash
# Daemon status
.claude/hooks-daemon/bin/hooks-daemon status

# Configuration
.claude/hooks-daemon/bin/hooks-daemon config

# Handler list
.claude/hooks-daemon/bin/hooks-daemon handlers

# Recent logs
.claude/hooks-daemon/bin/hooks-daemon logs

# Python version
python --version

# OS information
uname -a
```

### Reporting issues

Follow [BUG_REPORTING.md](../../BUG_REPORTING.md) — the whole procedure. An
agent drives it with the `hooks-daemon` skill, args `issue-report`.

**Do not paste the output gathered above into an issue.** That tracker is
public and an issue cannot be retracted: editing leaves the original in the
edit history, and deleting does not reach what GitHub already served, emailed
and indexed. `config` and `logs` reproduce your project's configuration and
whatever your session was handling, and "with sensitive values removed" asks
you to recognise every one of them by eye, once, under no time pressure — which
is the check that fails.

The generator asks for a controlled field set instead and gathers no hostname,
git remote, `.env`, config dump or logs at all. In a client project,
`gh issue create` against the daemon's repository is denied unless the body
came from it.

### CLI command reference

| Command             | Description                                                                                   |
| ------------------- | --------------------------------------------------------------------------------------------- |
| `status`            | Check if daemon is running, show PID and socket path                                          |
| `start`             | Start daemon in background                                                                    |
| `stop`              | Stop the running daemon                                                                       |
| `restart`           | Stop and start the daemon                                                                     |
| `logs`              | View in-memory log buffer                                                                     |
| `health`            | Check daemon health (memory, uptime)                                                          |
| `handlers`          | List all registered handlers                                                                  |
| `config`            | Show loaded configuration                                                                     |
| `config-validate`   | Validate config against schema (alias `validate-config`; path defaults to the project config) |
| `config-pin-check`  | Say whether the release in `daemon.expected_version` starts with the config (read-only)       |
| `config-diff`       | Compare your config to default                                                                |
| `config-merge`      | Merge new defaults into your config                                                           |
| `init-config`       | Generate a configuration template                                                             |
| `repair`            | Repair broken virtual environment                                                             |
| `repair-install`    | Redeploy hook stubs and init.sh, check them with `bash -n` (see Recovery above)               |
| `generate-playbook` | Generate acceptance test playbook                                                             |
| `defences`          | List the active Defences (content and commit gates), one record each (see below)              |

`defences --json` is the machine-readable listing of the active Defences for a Defence Before Fix
tool. A Defence is a content gate or a commit gate: a blocking handler that finds a class of
defect in what is written or committed. Action guards (destructive git, pipes and the like)
are not Defences and are not listed; `explain-rule --list` covers every rule, Defence or not.
It reads the loaded config through the same generator as `generate-docs`, and each handler's
rules from the index `explain-rule` uses, so it adds no list of its own. A handler is listed
when it declares a `defect_class`. One record per rule of each enabled Defence, plus one
rule-less record per enabled blocking Defence that declares no rule (`rule_id` and `statement`
are `null`). Fields: `rule_id`, `handler`, `handler_class`, `event`, `priority`, `behavior`,
`statement`, `defect_class` (the handler's declared class, such as `qa-suppression`; never
`null` in this listing), `docs` (the command that prints the full text) and
`detector_entry_point` (`hooks-daemon probe <event> --only <handler>`, which runs that one
handler alone). `detector_entry_point` is `null` for a
handler whose event is not a wired hook event. A project handler appears only if it declares a
`defect_class`. Without `--json` it prints one tab-separated line per record.
