# Getting Started with Claude Code Hooks Daemon

This guide walks you through installing and configuring the Claude Code Hooks Daemon in your project.

---

## What is the Hooks Daemon?

The Claude Code Hooks Daemon is a background process that intercepts Claude Code hook events and runs handler logic against them. It provides:

- **Safety protection** -- blocks destructive commands like `git reset --hard` and `sed -i` before they execute
- **Code quality enforcement** -- prevents QA suppression comments (`# noqa`, `// eslint-disable`, etc.)
- **Workflow automation** -- injects git context, enforces TDD, validates plans
- **Faster response times** -- a long-running daemon with Unix socket IPC replaces the cold Python start each hook event would otherwise pay: ~45 ms end-to-end against ≥198 ms one-shot (~4.4x), of which daemon-side dispatch is ~1.8 ms. Most of what remains is the bash forwarder spawning `jq` and `python3`, not the daemon

When Claude Code fires a hook event (for example, before running a Bash command), the daemon evaluates it against a chain of handlers and returns a decision: allow, deny, or add context.

---

## Prerequisites

Before installing, make sure you have:

- **Python 3.11 or higher**

  ```bash
  python3 --version
  # Must show 3.11, 3.12, or 3.13
  ```

- **Claude Code CLI** installed and working

- **Git** installed (the installer clones the daemon repository)

- **Clean git state** in your project (no uncommitted changes)

  ```bash
  git status --short
  # Should show nothing
  ```

---

## Installation

### Quick Install (Recommended)

From your **project root** (the directory containing `.claude/` and `.git/`):

```bash
# Download the installer inside the repo — the daemon blocks writes outside it,
# and untracked/ is gitignored and survives a container restart
# (the daemon is not installed yet, so make its scratch entry by hand)
dir="untracked/scratch/ttl-60m/$(date +%s)-install"
mkdir -p "$dir"
curl -fsSL https://raw.githubusercontent.com/Edmonds-Commerce-Limited/claude-code-hooks-daemon/main/install.sh -o "$dir/hooks-daemon-install.sh"

# Inspect it (good security practice)
cat "$dir/hooks-daemon-install.sh"

# Run it
bash "$dir/hooks-daemon-install.sh"
```

This installer will:

1. Validate prerequisites (git, Python 3.11+)
2. Clone the daemon to `.claude/hooks-daemon/`
3. Create an isolated virtual environment
4. Deploy hook forwarder scripts to `.claude/hooks/`
5. Generate `settings.json` for Claude Code hook registration
6. Create a default `hooks-daemon.yaml` configuration
7. Start the daemon and verify it is running

### Install a Specific Version

```bash
dir="untracked/scratch/ttl-60m/$(date +%s)-install"
mkdir -p "$dir"
curl -fsSL https://raw.githubusercontent.com/Edmonds-Commerce-Limited/claude-code-hooks-daemon/main/install.sh -o "$dir/hooks-daemon-install.sh"
DAEMON_BRANCH=v2.7.0 bash "$dir/hooks-daemon-install.sh"
```

### Create .gitignore (Required After Install)

The installer will display the required `.claude/.gitignore` content. You **must** create this file before committing:

```bash
cp .claude/hooks-daemon/.claude/.gitignore .claude/.gitignore
```

Then commit the installation:

```bash
git add .claude/
git commit -m "Install Claude Code Hooks Daemon"
git push
```

### Restart Claude Code

After installation, **restart your Claude Code session**. Hooks will not activate until Claude reloads `.claude/settings.json`.

---

## First Run

After restarting your Claude Code session, the daemon starts automatically on the first hook call (lazy startup). You can also manage it manually.

### Check Daemon Status

```bash
.claude/hooks-daemon/bin/hooks-daemon status
```

You should see output indicating the daemon is **RUNNING** with a PID and socket path.

### Test That Hooks Work

Each test payload below carries `"synthetic_source": "manual-probe"`. That
marks it as a probe, so the daemon's verdict log does not count it as one of
your agent's real tool calls.

Test a safe command (should be allowed):

```bash
echo '{"tool_name": "Bash", "tool_input": {"command": "ls -la"}, "synthetic_source": "manual-probe"}' \
  | bash .claude/hooks/pre-tool-use
```

Expected: `{}` (empty JSON, meaning "allow").

The `probe` command does the same, sets the marker for you, and prints the
decision in words:

```bash
.claude/hooks-daemon/bin/hooks-daemon probe PreToolUse --json '{"tool_name": "Bash", "tool_input": {"command": "ls -la"}}'
```

Expected: `decision: allow`.

### Confirm a Handler Actually Fires (Optional)

The check above proves the pipeline is connected, but an "allow" looks identical to a daemon that is doing nothing. To see a handler actually make a decision, send it something it is supposed to block. Make an entry with `dir=$(.claude/hooks-daemon/bin/hooks-daemon scratch new probe --ttl 5m)` and save this payload as `"$dir/probe-destructive-git.json"`:

```json
{"tool_name": "Bash", "tool_input": {"command": "git reset --hard"}}
```

```bash
.claude/hooks-daemon/bin/hooks-daemon probe PreToolUse --file "$dir/probe-destructive-git.json"
```

Expected: `decision: deny`, with a reason from the `destructive_git` handler. Nothing is executed — the hook only inspects the command. The payload is in a file because the guards also judge an agent's own command: an `echo` that spells out `git reset --hard` is itself blocked when Claude Code runs it.

This is strictly better evidence than a "hook is alive" message: it exercises a real handler, its matching logic, and the deny path all at once.

---

## Understanding the Config

The daemon is configured through `.claude/hooks-daemon.yaml`. Here is the basic structure:

```yaml
version: "2.0"

# Daemon process settings
daemon:
  idle_timeout_seconds: 600  # Auto-shutdown after 10 minutes idle
  log_level: INFO            # DEBUG, INFO, WARNING, ERROR

# Handler configuration, grouped by event type
handlers:
  pre_tool_use:    # Runs before tool execution
    destructive_git: {enabled: true, priority: 10}
    sed_blocker: {enabled: true, priority: 10}
    # ... more handlers ...

  post_tool_use:   # Runs after tool execution
    lint_on_edit: {enabled: true, priority: 25}

  session_start:   # Runs when a session begins
    git_upstream_checker: {enabled: true, priority: 56}

  # ... more event types ...

# Daemon plugins: handler modules the daemon loads (not Claude Code plugins)
plugins:
  paths: []
  plugins: []
```

Each handler has:

- **enabled** -- `true` or `false` to toggle it
- **priority** -- lower numbers run first; determines execution order

For full configuration details, see the [Configuration Guide](CONFIGURATION.md).

---

## Enabling Your First Handlers

The default config enables several safety handlers out of the box. Here are the most important ones and what they do:

### 1. Destructive Git Blocker (enabled by default)

```yaml
destructive_git: {enabled: true, priority: 10}
```

Blocks commands that permanently destroy data: `git reset --hard`, `git clean -f`, `git push --force`, `git checkout -- file`, `git restore`, and `git stash drop/clear`. When triggered, it tells Claude to ask the user to run the command manually.

### 2. Sed Blocker (enabled by default)

```yaml
sed_blocker: {enabled: true, priority: 10}
```

Blocks all `sed` command usage. Claude frequently gets sed syntax wrong, which can corrupt files at scale. The handler directs Claude to use the Edit tool instead, which is safe, atomic, and trackable.

### 3. Absolute Path Enforcer (enabled by default)

```yaml
absolute_path: {enabled: true, priority: 12}
```

Ensures file operations use absolute paths, preventing mistakes from relative path resolution in different working directories.

### 4. Curl Pipe Shell Blocker (enabled by default)

```yaml
curl_pipe_shell: {enabled: true, priority: 15}
```

Blocks dangerous patterns like `curl ... | bash` that download and execute arbitrary code.

### Enabling Additional Handlers

To enable a handler that is off by default, change `enabled: false` to `enabled: true` in your config. For example, to enable TDD enforcement:

```yaml
handlers:
  pre_tool_use:
    tdd_enforcement: {enabled: true, priority: 35}
```

Then restart the daemon:

```bash
.claude/hooks-daemon/bin/hooks-daemon restart
```

### Handler Options

Many handlers have configurable options (e.g. `blocking_mode`, `mode`, `priority`). For the full per-handler options reference, see **[Handler Reference → Options](HANDLER_REFERENCE.md)**.

---

## Verifying It Works

### Trigger a Safety Handler

In your Claude Code session, ask Claude to run a destructive git command:

> "Run `git reset --hard HEAD`"

You should see Claude's attempt blocked with a message explaining why the command is dangerous and suggesting safe alternatives.

### Check Handler Status

Generate a report of all handlers and their current state:

```bash
.claude/hooks-daemon/bin/hooks-daemon handlers
```

This shows every handler, whether it is enabled or disabled, its priority, and its tags.

### View Daemon Logs

```bash
.claude/hooks-daemon/bin/hooks-daemon logs
```

Logs show which handlers matched, what decisions were made, and any errors.

---

## Common Daemon Commands

```bash
# Check if daemon is running
.claude/hooks-daemon/bin/hooks-daemon status

# Start the daemon (usually not needed -- lazy startup handles this)
.claude/hooks-daemon/bin/hooks-daemon start

# Stop the daemon
.claude/hooks-daemon/bin/hooks-daemon stop

# Restart after config or code changes
.claude/hooks-daemon/bin/hooks-daemon restart

# View recent logs
.claude/hooks-daemon/bin/hooks-daemon logs
```

---

## Next Steps

- **[Configuration Guide](CONFIGURATION.md)** -- Full reference for all config options, handler settings, priority system, daemon plugins, and environment variables
- **[Claude Code Plugins](CLAUDE_CODE_PLUGINS.md)** -- Using Claude Code plugins alongside the daemon: scope, trust, and how plugin hooks interact with the daemon's
- **[Handler Reference](HANDLER_REFERENCE.md)** -- Detailed documentation for every built-in handler
- **[Troubleshooting](TROUBLESHOOTING.md)** -- Common issues and how to fix them
- **README.md** (project root) -- Architecture overview, changelog, and development guide
