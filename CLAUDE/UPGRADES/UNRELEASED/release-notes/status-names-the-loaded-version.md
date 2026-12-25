# Callout: Status names the version the running daemon has loaded

**Plan**: 00672
**Audience**: everyone who upgrades a daemon

**`hooks-daemon status` prints the version the running daemon has loaded** (issue #1085). The daemon answers for itself, so this is the code in use, not the code on disk. When the two are the same there is one line, `Version: vX.Y.Z`. When they differ, or when the daemon names no version, there is a line that starts with `WARNING:` and gives the restart command. The exit code still says only whether the daemon runs. A daemon from before this release names no version, so the warning also shows between the upgrade and the restart.

**Two `cron-pause` commands at the same moment both stand** (issue #1070). Both reported success, and the second one written dropped the other's pause. The same was true of `cron-resume` beside `cron-pause`. The second command now waits for the first.
