# Callout: the voted delete of a held branch works for a non-root user

**Plan**: none (GitHub #868, #869)
**Audience**: operators

The "known limitation for a non-root user" in the v3.80.5 notes is lifted: the voted delete of a branch a linked worktree holds now judges the processes whose working directory can be read, and for a process it cannot read (one under `sudo`, a setuid program or a tool with file capabilities) it prints a warning naming the pid instead of refusing. An unreadable background record, or a process table nothing could be read from, still refuses. When a holder is in use, the refusal now names each process (pid and shortened command line) or recorded background command that holds the worktree, and `delete-branch --dry-run` reports the same blocker in text and in `--format json`; the JSON also carries a `warnings` list.
