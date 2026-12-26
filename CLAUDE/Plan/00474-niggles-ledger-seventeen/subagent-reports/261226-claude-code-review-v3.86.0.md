# Claude Code changelog review for v3.86.0

- FROM: 2.1.357 (the version v3.85.0 reviewed through)
- TO: 2.1.358 (`claude --version` on the release host, 2026-12-26)

| Version | Change | Class | Reason |
| ------- | ------ | ----- | ------ |
| 2.1.358 | Windows: auto mode checks an `rm` in Git Bash whose target is not written out | no impact | Claude Code's own permission mode on Windows; no hook event, field or setting changes |

Nothing to adopt, and no change to how instruction files load.
