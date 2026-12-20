# Callout: a session can retire its own scratch entries now

**Plan**: none (GitHub #858)
**Audience**: operators

Until now the only sanctioned way to remove scratch was the TTL sweep: a session could not clear what it had just finished with, and the sweep skips the running session's own directory. `hooks-daemon scratch retire` is the missing verb.

- **Usage.** `hooks-daemon scratch retire <entry> [<entry> ...] [--dry-run]` removes the named entries of the caller's own session directory (`untracked/scratch/s-<UTC>-<session id>/`, found as `scratch new` finds it) at once, with no TTL wait and no whole-tree sweep run. It prints one line per entry and exits non-zero if any entry was refused. `--dry-run` judges and reports without deleting.
- **Only proven-disposable entries go.** Each entry is judged fresh, by walking it now, with the sweep's own verdicts, and is deleted through the sweep's own deletion path (permanent, with the same disposal event line) only when the verdict is DISPOSABLE. A cached inventory is never read.
- **Every refusal names its reason.** An entry that is in use (a process working directory, an open file, a recorded background command), holds a git repository with unpushed or dirty work (nested repositories included), is named by a tracked file, carries a `.scratch-keep` marker, is protected, is uncertain, or holds content that could not be read is refused and left alone. A classification that is incomplete refuses every entry.
- **Own session only.** An entry in another session's directory, outside scratch, reached by `..`, or behind a link that leaves the directory is refused.
- **The standing authorisation text already allows it.** Removing your own finished scratch directly is expected; the sweep stays the safety net.
