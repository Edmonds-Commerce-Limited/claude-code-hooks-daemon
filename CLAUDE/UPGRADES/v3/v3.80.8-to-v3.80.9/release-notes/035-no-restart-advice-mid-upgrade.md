# Callout: no restart advice while an upgrade is restarting the daemon itself

**Plan**: none (GitHub #964)
**Audience**: client projects

After an upgrade that installs the new version and restarts the daemon itself, a session could still be shown "DAEMON VERSION CHANGED UNDERNEATH THIS SESSION" telling it to restart. A prompt served by the old daemon, between the upgrade writing the new files and its own restart, saw the versions differ. The advisory is now held back while the upgrade's lock is live, because the upgrade's own restart is the remedy. If the upgrade dies, the lock goes stale after 10 minutes and the advisory returns, so a daemon that really is left behind is still reported.
