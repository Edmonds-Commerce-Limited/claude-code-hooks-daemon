# Callout: a usage reading of another host's daemon no longer pauses a session

**Plan**: 00672
**Audience**: operators

**Two daemons that share one checkout, for example one in a container and one on its host, no longer act on each other's usage reading** (issue #1166). Both write `usage-snapshot.json`, and a daemon that had no reading since its start took the last one from there, even when the other side works on a different account. That could pause a session, or let it go on, by a figure that was not its own.

The file now marks which host wrote it, as a digest and not by name. A daemon falls back only to a file from its own host, and otherwise treats usage as unknown until the first reading of its own, which comes with the first status line. A file from before the upgrade has no mark and is still read.

`hooks-daemon session-state` reports the file's reading whoever wrote it, as before.

**Not solved:** two accounts served by one and the same daemon still share its reading.
