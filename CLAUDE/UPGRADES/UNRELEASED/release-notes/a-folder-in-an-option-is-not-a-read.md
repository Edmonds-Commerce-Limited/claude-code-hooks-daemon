# Callout: `--project-root` is not read as a search of the project

**Plan**: 00672
**Audience**: projects that enable `quarantine_artefact_read_guard`

**The guard no longer refuses a run because an option names a folder that holds a quarantined file** (issue #1082). `bin/hooks-daemon worktree-reap --project-root <repo>` was refused in a repository with such a file, though it prints none.

- The daemon's own launcher passes without a word. It is known by its real path, not by its name: another program at `bin/hooks-daemon` gets no such trust.
- Any other script or program that is given such a folder as the value of a long option (`--root DIR`, `--root=DIR`) is allowed with a warning that names the folder. The word after a long option counts as its value, so `./scan.sh --verbose DIR` warns too.

Refused as before: a quarantined file written out anywhere in the command, also as an option's value, and a folder handed to a script as a plain word (`./scan.sh DIR`). The refusal now says that a folder can be the cause.
