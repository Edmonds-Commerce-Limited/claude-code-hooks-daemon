## 13:06 · action · —

PR #514 merged: the scratch hot path no longer re-reads the config on every Bash event. Main fast-forwarded to d75d97805 and the daemon restarted clean. Next hot spots stay as planned: the secret guard's Write scan (with the #516 fail-open first) and the forwarder.
