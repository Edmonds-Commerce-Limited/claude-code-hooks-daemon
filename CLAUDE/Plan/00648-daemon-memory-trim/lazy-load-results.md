# Plan 00648 Task 2.1: lazy-load results

Measured with `scripts/measure_daemon_memory.py` (`handlers` and `importtime` modes, see BASELINE.md "Reproduce"), Python 3.13.5, aarch64 Linux. Before figures are BASELINE.md's (main `9d738b4d0`); after figures are this branch.

## What moved (row 3)

Module-level imports in `daemon/cli.py` and `daemon/work_queue_cli.py` that only a command uses are now imported inside it: `core.branch_inventory`, `utils.github_issue_validity` and `utils.workable_issues` (work-queue `done`), `issue_report.build` and `.upstream` and `install.release_notes` (`issue-report`), `install.repair_install` (`repair-install`), `utils.report_scrubbing` (`bug-report`). `mdformat` is imported inside `format_markdown_text` rather than at the top of `utils/markdown_format.py`. `psutil` stays: the start path calls it (`process_verification`, `safe_signal`), so it is not command-only.

## Figures

| Measure                                         | Before | After     |
| ----------------------------------------------- | ------ | --------- |
| VmRSS after importing `daemon.cli` + `server`   | 53,928 | 51,660    |
| VmRSS after discovering all 228 handler modules | 83,496 | 83,652    |
| `import daemon.cli`, cumulative ms              | 815    | about 733 |

The discovery figure is unchanged within noise: the handlers import `mdformat` users and the other modules anyway during discovery, so the saving is the core-import 2.3 MB and about 80 ms, not the 5-15 MB estimated. Row 2 (see `lazy-load-analysis.md`) is where the remaining handler cost sits.

## Regression test

`tests/unit/daemon/test_cli_import_footprint.py` imports the entry modules in a fresh interpreter and asserts the command-only modules are not in `sys.modules`.
