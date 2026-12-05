# Callout: the daemon's caches keyed by paths and patterns now stop growing

**Plan**: 00648
**Audience**: operators

Three in-memory caches were keyed by open-ended values and had no size limit:
the path-exclusion pattern cache (now capped at 512 entries), the shell
snapshot cache (64 directories) and the hooks-daemon repository detection cache
(256 paths). Each now drops its oldest entry past the cap and recomputes it if
it is asked for again, so results are unchanged. The per-transcript spend
records also drop an entry left idle for an hour; before, a sub-agent that never
stopped kept its records for the life of the daemon. Nothing to configure.
