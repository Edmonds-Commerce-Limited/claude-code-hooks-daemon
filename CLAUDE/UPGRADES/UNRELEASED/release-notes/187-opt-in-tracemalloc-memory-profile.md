# Callout: opt-in memory profile for the daemon

**Plan**: 00648
**Audience**: operators

- **What changed.** Setting `HOOKS_DAEMON_TRACEMALLOC=1` before the daemon starts makes it trace its own allocations. With `HOOKS_DAEMON_TRACEMALLOC_INTERVAL_SECONDS=<n>` it also writes a snapshot to `untracked/tracemalloc/` every `n` seconds. A value that is not understood is logged at ERROR and the daemon starts without the profile.
- **Action.** None. It is off by default and costs nothing when off. Turn it on only to diagnose memory growth: tracing multiplies the daemon's memory use.
