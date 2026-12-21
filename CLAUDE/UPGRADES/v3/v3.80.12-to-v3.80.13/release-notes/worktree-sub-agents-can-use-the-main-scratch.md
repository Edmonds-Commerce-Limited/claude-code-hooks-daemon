# Callout: a worktree sub-agent can write the main checkout's scratch, and the scratch fix line works from a worktree

**Plan**: none (GitHub #328, #1007)
**Audience**: everyone

A sub-agent bound to a linked worktree was refused (R-SUBAGENT-CROSS-WORKTREE-WRITE) when it wrote a commit-message file, a journal body or a report into the main checkout's `untracked/scratch/` or `untracked/agent-reports/`, the places the scratch rules and coordinators' briefs name. Those directories are gitignored and hold no branch's work, so a write below them is no longer a crossing. The check uses the symlink-resolved path, so a link inside scratch that points into the tree is still refused, and so is a linked worktree that sits under the scratch directory. Every other path in the main checkout is still refused. Separately, the `scratch_unowned_entry` advisory and refusal now name the daemon wrapper by its absolute path, since its `bin/` directory does not exist inside a linked worktree. For an entry inside a linked worktree, they also say to run `scratch new` with the working directory inside that worktree, so the entry is made in the worktree's own scratch.
