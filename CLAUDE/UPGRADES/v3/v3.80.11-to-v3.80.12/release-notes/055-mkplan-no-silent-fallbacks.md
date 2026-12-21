# Callout: mkplan no longer falls back silently on an odd common git dir or a failed lock lookup

**Plan**: none (GitHub #987)
**Audience**: operators

After #981, `mkplan.bash` still decided quietly in two places. Each now says what it does on stderr, and none refuses a run it used to allow: the owner's rule is no silent fallback and no fail-closed either.

- **A common git dir that does not end in `.git` is mapped to its main checkout when one can be found.** For a linked worktree of a submodule (`.git/modules/<name>`), mkplan reads `core.worktree` from the common dir's `config` (relative to the common dir) and uses that main checkout's plan-storage config. A checkout whose own git dir is the common dir is its own main checkout.
- **With no main checkout to find, the worktree's own config decides, with a warning.** This covers a linked worktree of a bare repository (which has no main checkout at all), of a `--separate-git-dir` checkout, and a `core.worktree` that is not a directory. The warning names the worktree and the common dir. In hybrid storage, the daemon CLI's own check still refuses a common dir it cannot map.
- **A common-dir `config` that git cannot parse stops the run.** git itself refuses the repository ("bad config"), its message shows on stderr, and no plan is created.
- **A git older than 2.31 still works.** It echoes `--path-format` back instead of failing, so mkplan retries with the plain `--git-common-dir` and resolves the answer from the checkout. Only when that also fails, inside a checkout, does the run stop, with git's own message on stderr.
- **A failed lookup for the scaffold lock now warns on stderr.** git's own message stays visible, followed by a line saying mkplan uses the plan-dir lock and that concurrent runs in other worktrees will not share it. The run continues.
- **Redeploy the script.** `CLAUDE/Plan/mkplan.bash` is a copy of the bundled template; the deployed-artefact drift advisory reports a stale copy.
