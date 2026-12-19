# Callout: a leftover `thinking_mode` or `status_message` handler block no longer degrades the daemon

**Plan**: none (GitHub #900)
**Audience**: operators

The status-line handlers `thinking_mode` (removed in v3.31.0) and `status_message` (removed in v3.44.0) were missing from the retired-handler map, so a config that still carried `handlers.status_line.thinking_mode` or `handlers.status_line.status_message` reported an unknown-handler error and the daemon ran in degraded mode until the block was deleted by hand. Both names are now retired: the block is accepted silently, as the v3.31.0 release notes promised. It is still safe to delete the block. A test now reads the release notes and fails when a handler they announce as removed is not in the retired map.
