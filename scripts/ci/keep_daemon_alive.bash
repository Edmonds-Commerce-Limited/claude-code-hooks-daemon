#!/usr/bin/env bash
# Keep the live daemon from idling out during a long CI job.
#
# The daemon exits after daemon.idle_timeout_seconds (600) with no connection,
# and a CI job runs far longer than that between daemon uses. There is no
# environment or overlay route to that setting: it is read only from the TRACKED
# .claude/hooks-daemon.yaml, and editing that on the runner dirties the tree the
# tests read. So every INTERVAL seconds this opens a socket connection (which
# counts as activity) and starts the daemon when no socket answers.
#
# Run it in the background from a workflow step; bounded by LIFETIME seconds, and
# it dies with the job. Usage: keep_daemon_alive.bash [LIFETIME_SECONDS]
set -euo pipefail

lifetime="${1:-10800}"
interval=60

probe() {
  python - <<'PY'
import glob
import socket
import sys

alive = False
for path in glob.glob("untracked/daemon-*.sock"):
    try:
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(5)
            sock.connect(path)
        alive = True
    except OSError as exc:
        print(f"{path}: {exc}")
sys.exit(0 if alive else 1)
PY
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
