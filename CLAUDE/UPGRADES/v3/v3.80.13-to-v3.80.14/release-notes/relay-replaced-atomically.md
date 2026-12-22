# Callout: An upgrade no longer fails with "Text file busy" while the relay runs (GitHub #528)

**Plan**: none (GitHub #528)
**Audience**: operators

Both relay deploy routes wrote the new binary over the running relay in place, so an upgrade or provision while a hook ran through the relay failed with `OSError: Text file busy`. The new relay is now written beside the old one and renamed over it, and a running relay keeps its old file. A deploy that cannot be put in place is reported as not deployed and leaves no temporary file. `bash .claude/provision.sh`, the advice in the "relay binary not updated" banner, now works while the relay runs.
