# Callout: A daemon that grows past its memory ceiling now recycles itself

**Plan**: 00648
**Audience**: operators

- **What changed.** The daemon checks its own resident memory every 10 seconds. Past `daemon.memory.rss_ceiling_mib` (default `768`, about twice the 350 MiB high-water seen on a live daemon) it logs a WARNING, finishes the requests in flight, exits cleanly and releases its socket, lock and discovery file. The next hook call lazy-starts a fresh daemon, as after an idle timeout, so no hook call is lost. `hooks-daemon status` shows `RSS ceiling: 768 MiB` and, once a recycle has happened, `Last RSS recycle: <time> at <N> MiB (ceiling 768 MiB)`. On a host with no readable `/proc` the check is inert and says so once at INFO.
- **Action.** None. Raise `daemon.memory.rss_ceiling_mib` if your daemon legitimately holds more, or set it to `0` to disable the ceiling. A negative value is refused by config validation.
