# Callout: a project whose pre-push landing hook cannot run is now told so

**Plan**: none (GitHub #919)
**Audience**: operators

- **New SessionStart advisory `pre_push_hook_gap_checker` (on by default, never blocks).** When `core.hooksPath` points away from the clone's own `<common git dir>/hooks`, the daemon never writes its pre-push landing hook there, so pushes went unchecked with nothing said. A new session now prints a warning naming the effective hooks directory and the fix: chain the daemon's hook from that directory's `pre-push` (the warning prints the exact command) or install the hook there. It is silent when the hook is in place, including when that directory's `pre-push` already chains to the daemon.
- **The daemon log says it too.** At startup, a `manual` answer from the hook install is now logged at WARNING with the same reason, instead of at INFO.
- **Nothing to configure.** To turn the advisory off, set `handlers.session_start.pre_push_hook_gap_checker.enabled: false`.
