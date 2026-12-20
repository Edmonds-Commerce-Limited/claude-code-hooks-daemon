# Callout: `issue-report` accepts a citation of the daemon's shipped scripts

**Plan**: none (GitHub #978)
**Audience**: operators

`bin/hooks-daemon issue-report` used to refuse any `source_citation` outside `src/claude_code_hooks_daemon/`, so a defect in the daemon's own install, upgrade or provision scripts had to cite an unrelated Python file.

- **Accepted citations.** `file:line` relative to the daemon root, in `src/claude_code_hooks_daemon/`, `scripts/`, `bin/`, or the root scripts `install.sh`, `install.py`, `init.sh`, `provision.sh` and `daemon.sh`. The line-count check is the same as for Python source.
- **Still refused.** A client project's own paths, absolute paths, `..` escapes, symlinks that leave the daemon root, and anything else in the clone (`tests/`, `CLAUDE/`, `untracked/`, docs).
- **Privacy is unchanged.** The report body carries only the daemon-root-relative citation, never an absolute or resolved path. The refusal message now names the accepted trees.
