# Callout: mkplan no longer falls back silently on an odd common git dir or a failed lock lookup

**Plan**: none (GitHub #987)
**Audience**: operators

After #981, `mkplan.bash` still decided quietly in two places. Both now say what they do or stop.

- **A common git dir that does not end in `.git` is mapped to its main checkout, or the run stops.** This covers a linked worktree of a submodule (`.git/modules/<name>`) and of a bare repository. mkplan reads `core.worktree` from the common dir's `config` (relative to the common dir) and reads the plan-storage config of that main checkout. Without `core.worktree`, a checkout whose own git dir is the common dir is its own main checkout. Otherwise mkplan dies naming the common dir. It no longer reads the worktree's own config.
- **An answer that is not an absolute directory is fatal.** A git too old for `--path-format` echoes the option or answers a relative path; mkplan stops with git's answer in the message instead of guessing.
- **A failed lookup for the scaffold lock now warns on stderr.** git's own message stays visible, followed by a line saying mkplan uses the plan-dir lock and that concurrent runs in other worktrees will not share it. The run continues: it is a warning, not a failure.
- **Redeploy the script.** `CLAUDE/Plan/mkplan.bash` is a copy of the bundled template; the deployed-artefact drift advisory reports a stale copy.
