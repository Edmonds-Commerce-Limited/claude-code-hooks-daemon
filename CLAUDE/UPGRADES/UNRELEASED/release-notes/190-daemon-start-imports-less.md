# Callout: The daemon no longer loads command-only code at start

**Plan**: 00648

**Audience**: operators

The daemon's entry module (`daemon.cli`) used to import the code behind commands a running daemon never executes: the work-queue `done` helpers and the branch inventory they use, the issue-report builder, the install repair code, the report scrubber and `mdformat`. Each is now imported inside the command that uses it. Nothing changes in what any command or handler does.

Measured on a throwaway root with `scripts/measure_daemon_memory.py handlers`, a fresh interpreter that has imported `daemon.cli` and `daemon.server` holds 51.7 MB RSS instead of 53.9 MB (about 2.3 MB less), and importing `daemon.cli` takes about 0.73 s instead of 0.82 s. `hooks-daemon work-queue done`, `issue-report`, `repair-install` and `format-markdown` each pay the import on first use.

Loading only the enabled handler modules was assessed and deferred; see `CLAUDE/Plan/00648-daemon-memory-trim/lazy-load-analysis.md`.
