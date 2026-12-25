#!/usr/bin/env bash
# Debug utility for introspecting hook events
# Usage:
#   ./scripts/debug_hooks.sh start "message"
#   ./scripts/debug_hooks.sh stop

set -euo pipefail
# A git hook names its own repository in these, and they win over git -C.
unset GIT_DIR GIT_WORK_TREE GIT_COMMON_DIR GIT_INDEX_FILE

BACKUP_FILE=".claude/hooks-daemon.yaml.debug_backup"
PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Load SSOT venv resolver (v3.7.0+ fingerprint-keyed + legacy fallback).
if [ -f "${SCRIPT_DIR}/install/venv_resolver.sh" ]; then
    # shellcheck source=install/venv_resolver.sh
    source "${SCRIPT_DIR}/install/venv_resolver.sh"
fi

# Self-install: daemon_dir IS the project root. resolve_existing_venv_python
# returns an absolute path, so we no longer need the legacy relative path.
if declare -F resolve_existing_venv_python > /dev/null; then
    VENV_PYTHON="$(resolve_existing_venv_python "$PROJECT_ROOT")"
else
    # FAIL FAST rather than falling back to the retired pre-v3.7.0
    # untracked/venv/ layout, which exists on no current install.
    echo "ERROR: venv resolver not available; cannot resolve the daemon virtualenv" >&2
    exit 2
fi

# Find the daemon socket. TWO layouts exist and both are supported:
#   self-install   — the daemon IS the project:  <root>/untracked/
#   client install — vendored subtree:           <root>/.claude/hooks-daemon/untracked/
# Suffixed (container) and unsuffixed (desktop) socket names are matched by the
# same glob in either layout.
#
# Plan 00419 N1: each directory is tested before it is searched, and nothing is
# piped. `find` on a missing directory exits non-zero, and under
# `set -euo pipefail` a failing command substitution killed this script outright
# — before it could reach the CLAUDE_HOOKS_SOCKET_PATH fallback below, making
# that documented escape hatch unreachable on exactly the layout that needed it.
# Reading from a process substitution rather than a pipe keeps the assignment in
# THIS shell (a pipe would subshell it and discard the result) and avoids the
# SIGPIPE a `| head -n1` can raise in the producer once the reader closes early.
# `read` is used rather than `mapfile`, which is bash 4+ and breaks on macOS
# /bin/bash 3.2.57 — the portability gate this project enforces.
SOCKET_PATH=""
for socket_dir in "$PROJECT_ROOT/untracked" "$PROJECT_ROOT/.claude/hooks-daemon/untracked"; do
    if [[ -d "$socket_dir" ]]; then
        while IFS= read -r found_socket; do
            SOCKET_PATH="$found_socket"
            break
        done < <(find "$socket_dir" -name "daemon*.sock")
        if [[ -n "$SOCKET_PATH" ]]; then
            break
        fi
    fi
done

if [[ -z "$SOCKET_PATH" ]]; then
    # Fallback: check for env var override
    SOCKET_PATH="${CLAUDE_HOOKS_SOCKET_PATH:-}"
fi

if [[ -z "$SOCKET_PATH" ]]; then
    echo "ERROR: No daemon socket found in $PROJECT_ROOT/untracked/ or $PROJECT_ROOT/.claude/hooks-daemon/untracked/"
    echo "Is the daemon running? Use the hooks-daemon skill to check health (Skill tool: skill=hooks-daemon, args=health)"
    exit 1
fi

if ! venv_python_usable "$VENV_PYTHON"; then
    echo "ERROR: venv Python not usable at $VENV_PYTHON"
    exit 1
fi

# Check if we're in debug mode
is_debug_active() {
    [[ -f "$BACKUP_FILE" ]]
}

# Send log marker to daemon
send_log_marker() {
    local message="$1"

    if [[ ! -S "$SOCKET_PATH" ]]; then
        echo "WARNING: Daemon socket not found at $SOCKET_PATH, marker not logged" >&2
        return 1
    fi

    # Send system request to log marker via Python (more reliable than nc)
    cd "$PROJECT_ROOT"
    $VENV_PYTHON -c "
import socket
import json
sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
sock.connect('$SOCKET_PATH')
request = {'event': '_system', 'hook_input': {'action': 'log_marker', 'message': '$message'}}
sock.sendall((json.dumps(request) + '\n').encode())
sock.shutdown(socket.SHUT_WR)
sock.close()
" 2>/dev/null || echo "WARNING: Failed to send marker" >&2
}

case "${1:-}" in
    start)
        # START DEBUG SESSION
        if [[ -z "${2:-}" ]]; then
            echo "ERROR: Please provide boundary message"
            echo "Usage: $0 start \"your message\""
            exit 1
        fi

        BOUNDARY_MSG="$2"

        echo "=== Starting debug session: $BOUNDARY_MSG ==="

        # Enable DEBUG logging via environment variable (no config changes needed)
        if ! is_debug_active; then
            # Create marker file to track debug mode
            touch "$BACKUP_FILE"
            echo "✓ Enabled DEBUG logging via HOOKS_DAEMON_LOG_LEVEL"

            # Daemon may or may not be running — tolerate non-zero without aborting set -e.
            if "$VENV_PYTHON" -m claude_code_hooks_daemon.daemon.cli stop 2>/dev/null; then :; fi
            sleep 1
            # Start daemon with DEBUG log level via environment variable
            HOOKS_DAEMON_LOG_LEVEL=DEBUG "$VENV_PYTHON" -m claude_code_hooks_daemon.daemon.cli start
            sleep 0.5
            echo "✓ Daemon restarted with DEBUG logging"
        else
            echo "✓ DEBUG logging already active"
        fi

        # Insert START boundary marker into daemon logs
        send_log_marker "START BOUNDARY: $BOUNDARY_MSG"
        echo "✓ Boundary marker logged"

        echo ""
        echo "Debug session started. Perform your test actions now."
        echo "When done, run: $0 stop"
        ;;

    stop)
        # STOP DEBUG SESSION
        if ! is_debug_active; then
            echo "ERROR: Not currently in a debug logging session"
            echo "Start one with: $0 start \"message\""
            exit 1
        fi

        echo "=== Stopping debug session ==="

        # Insert END boundary marker into daemon logs
        send_log_marker "END BOUNDARY"
        sleep 0.2  # Give daemon time to log the marker

        # Capture logs and extract between boundaries. In-repo (Plan 00333):
        # a hook-flow capture is diagnostic evidence, and the container's temp
        # directory is wiped on restart -- losing exactly the artefact the run
        # existed to produce.
        SCRATCH_DIR="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}/untracked/scratch"
        mkdir -p "$SCRATCH_DIR"
        OUTPUT_FILE="$SCRATCH_DIR/hook_debug_$(date +%Y%m%d_%H%M%S).log"
        TEMP_LOGS="$SCRATCH_DIR/hook_debug_all_$$.log"

        "$VENV_PYTHON" -m claude_code_hooks_daemon.daemon.cli logs --level DEBUG --count 1000 > "$TEMP_LOGS" 2>&1

        # Extract logs between START and END boundaries (inclusive)
        awk '
            /=== START BOUNDARY:/ { capturing=1 }
            capturing { print }
            /=== END BOUNDARY ===/ { capturing=0; exit }
        ' "$TEMP_LOGS" > "$OUTPUT_FILE"

        # Clean up
        rm -f "$TEMP_LOGS" "$BACKUP_FILE"

        # Restart daemon without DEBUG env var (will use config log level).
        # Daemon may or may not be running — tolerate non-zero without aborting set -e.
        if "$VENV_PYTHON" -m claude_code_hooks_daemon.daemon.cli stop 2>/dev/null; then :; fi
        sleep 1
        "$VENV_PYTHON" -m claude_code_hooks_daemon.daemon.cli start

        echo "✓ Restored config log level"
        echo "✓ Daemon restarted"
        echo ""
        echo "Debug logs saved to: $OUTPUT_FILE"
        echo ""
        echo "=== Debug Log Summary ==="
        cat "$OUTPUT_FILE"
        ;;

    *)
        echo "Hook Debug Utility"
        echo ""
        echo "Usage:"
        echo "  $0 start \"message\"  - Start debug session with boundary message"
        echo "  $0 stop             - Stop session, dump logs, restore INFO level"
        echo ""
        echo "Example:"
        echo "  $0 start \"Testing planning mode hooks\""
        echo "  # ... perform your test actions ..."
        echo "  $0 stop"
        exit 1
        ;;
esac
