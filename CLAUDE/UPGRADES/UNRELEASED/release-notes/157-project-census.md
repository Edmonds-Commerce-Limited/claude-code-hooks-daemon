# Callout: `hooks-daemon project-census` shows the worktree sides and branch pools of every daemon install under your declared roots, read-only

**Plan**: 00646
**Audience**: operators

- **What it does.** `hooks-daemon project-census` finds the daemon installs (client installs and self-installs, main checkouts only) under the roots you declare, and prints for each one its linked worktrees counted by side (`live`, `foreign-side`, `truly-gone`, `unverifiable`, as in release note 144) and its branch pools (open, merged, parked). A `foreign-side` worktree names the side that owns it and says to judge it from that side. `--json` prints the same document; `--output FILE` writes it, but only inside this project's untracked directory.

- **Read-only.** All git runs through the daemon's single git runner with optional locks declined. The census never runs `fetch`, `ls-remote`, `status`, `gc` or any `worktree prune|lock|repair`, never writes the branch inventory cache into a scanned project, and writes nothing into a project at all. Each project gets `project_census.per_project_budget_seconds` of git time; a project that runs out prints a `SKIPPED:` line and the next is still read. Exit codes: 0 complete, 2 `--output` outside the untracked directory, 3 something skipped or unreadable, 4 an invalid config block or local file.

- **Where the roots live.** Never in tracked config: some projects keep `.claude/hooks-daemon.yaml` in a public repository, where a root path would publish a home directory and a team map would map the estate. They live in a census-only, gitignored local file, `project-census.yaml`, in the daemon's untracked directory: `untracked/project-census.yaml` in a self-install, `.claude/hooks-daemon/untracked/project-census.yaml` in a client install. Schema version 1:

  ```yaml
  version: 1
  roots:
    - path: ~/work/example # absolute, or ~/-prefixed
      team: example # optional
  ```

  With no file (or no roots) the command prints the exact path and this snippet and exits 0. A file that is unreadable, not YAML, or invalid exits 4 naming the reason; it is never read as an empty census.

- **Who sees what.** A human terminal sees every project. A session holding a teamchat seat sees only the projects under roots whose `team` it holds, plus a count of the withheld ones (no names, paths or per-team counts). A project under nested roots takes the team of the deepest root containing it, and a teamless deepest root makes its team unknown, so a seat withholds it. If the walk budget runs out, a seat is told the withheld count may be incomplete (exit 3). A teamchat runtime that does not resolve a seat sees none. An agent session with no team sees only its own project.

- **Config.** The tracked `project_census` block holds only `enabled`, `max_depth` and `per_project_budget_seconds`, and rejects a `roots` or `teams` key.
