# Callout: `delete-branch --remote-only --dry-run` shows each branch's verdict

**Plan**: 00665
**Audience**: everyone

`hooks-daemon delete-branch --remote-only --dry-run <name>...` now runs the same remote proof as the real delete and prints a verdict per branch, and deletes nothing. A branch the proof accepts is reported as `Would delete <remote>/<name> at <tip> (proof: <tier>)`; a branch it refuses is reported with the reason. The exit code is non-zero when any named branch was refused. `--dry-run` was previously a usage error with `--remote-only`; `--protected-ref` still is.

Branches are judged one by one. In a real delete, every proven branch is deleted and every refused one is reported with its reason, and the exit code is non-zero if any was refused.
