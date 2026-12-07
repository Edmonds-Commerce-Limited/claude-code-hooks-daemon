# Callout: A daemon that grows past its memory ceiling now recycles itself

**Plan**: 00648
**Audience**: operators

- **What changed.** The daemon checks its own resident memory every 10 seconds. Past `daemon.memory.rss_ceiling_mib` (default `768`, about twice the 350 MiB high-water seen on a live daemon) it logs a WARNING, removes its socket and PID file, finishes the requests in flight and exits cleanly. The next hook call lazy-starts a fresh daemon, as after an idle timeout, and a hook call that had already found the old daemon is sent once more after a start, so a recycle does not deny it. A call that still finds no daemon is denied for safety, as always. A daemon that is already over the ceiling at its first check logs an ERROR and keeps serving, so a ceiling set too low cannot recycle in a loop. `hooks-daemon status` shows `RSS ceiling: 768 MiB` and, once a recycle has happened, `Last RSS recycle: <time> at <N> MiB (ceiling 768 MiB)`, whether or not a daemon is running. On a host with no readable `/proc` the check is inert and says so once at INFO.
- **Action.** None. Raise `daemon.memory.rss_ceiling_mib` if your daemon legitimately holds more, or set it to `0` to disable the ceiling. Config validation refuses any other value under `256`, and any negative value.
