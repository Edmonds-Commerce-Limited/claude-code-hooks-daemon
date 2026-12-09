#!/usr/bin/env bash
# Keep the live daemon from idling out during a long CI job.
#
# The daemon exits after daemon.idle_timeout_seconds (600) with no connection,
# and a CI job runs far longer than that between daemon uses. There is no
# environment or overlay route to that setting: it is read only from the TRACKED
# .claude/hooks-daemon.yaml, and editing that on the runner dirties the tree the
# tests read. So every INTERVAL seconds this queries the daemon over its socket (which
# counts as activity) and starts the daemon when it is not running.
#
# Run it in the background from a workflow step; bounded by LIFETIME seconds, and
# it dies with the job. Usage: keep_daemon_alive.bash [LIFETIME_SECONDS]
set -euo pipefail

lifetime="${1:-10800}"
interval=60

# `status` exits 0 only for a live daemon, and for one it queries the daemon over its
# socket (cmd_status -> _query_daemon_health), which is the activity that resets the
# idle timer. The wrapper resolves its own interpreter. Output is captured so the
# job log stays quiet; the reason for a failure is printed when the probe fails.
probe() {
  local output
  if output=$(./bin/hooks-daemon status 2>&1); then
    return 0
  fi
  echo "$output"
  return 1
}

deadline=$((SECONDS + lifetime))
while [ "$SECONDS" -lt "$deadline" ]; do
  sleep "$interval"
  if ! probe; then
    # A restart here hides a crash unless it is reported, so say so in the job log.
    echo "::warning::hooks daemon was not answering on its socket; restarting it (a crash, or an idle exit despite the keep-alive)"
    ./bin/hooks-daemon start
  fi
done
