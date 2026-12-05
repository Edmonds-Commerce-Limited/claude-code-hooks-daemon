# Callout: `hooks-daemon status` now shows the daemon's memory

**Plan**: 00648
**Audience**: operators

- **What changed.** A running daemon's `status` output gains a line such as `Memory: 211 MiB RSS (peak 342 MiB)`, read from the daemon's own `/proc/<pid>/status` (`VmRSS` and `VmHWM`). Where `/proc` or those fields are unavailable (a non-Linux host), the line reads `Memory: unavailable`; `status` never fails because of it.
- **Action.** None. You can read the daemon's resident and peak memory without `ps`.
