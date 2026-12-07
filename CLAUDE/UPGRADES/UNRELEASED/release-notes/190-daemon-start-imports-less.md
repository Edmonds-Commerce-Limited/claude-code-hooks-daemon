# Callout: The daemon no longer loads command-only code at start

**Plan**: 00648

**Audience**: operators

The daemon's entry module (`daemon.cli`) used to import the code behind commands a running daemon never executes: the work-queue `done` helpers, the issue-report builder, the install repair code, the report scrubber and `mdformat`. Each is now imported inside the command that uses it, and the `issue_report` package re-exports its names lazily, so the one submodule the issue-filing handler needs no longer drags in the builder, assembler and scrubber. Nothing changes in what any command or handler does.

The saving in a running daemon is small. Measured on a throwaway root with `scripts/measure_daemon_memory.py peak` (no tracemalloc, median of the warm runs), RSS after the core imports falls from 54.2 MB to 51.3 MB (about 2.9 MB), but once the daemon has loaded its config and discovered its handlers it holds about 95.7 MB before and 94.9 MB after (about 0.9 MB, under 1%). Four of those modules stay resident because enabled handlers use them at runtime: `branch_inventory`, `github_issue_validity`, `workable_issues` and `issue_report.upstream`. `mdformat`, `repair_install`, `release_notes`, `issue_report.build` and `report_scrubbing` stay out of a daemon that has run handler discovery. `hooks-daemon work-queue done`, `issue-report`, `repair-install` and `format-markdown` each pay the import on first use.

Loading only the enabled handler modules was assessed and deferred; see `CLAUDE/Plan/Completed/00648-daemon-memory-trim/lazy-load-analysis.md`.
