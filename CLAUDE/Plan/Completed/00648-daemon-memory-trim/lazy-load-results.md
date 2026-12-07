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

The `handlers` discovery figure is unchanged within noise, so the saving is the core-import 2.3 MB and about 80 ms, not the 5-15 MB estimated. Row 2 (see `lazy-load-analysis.md`) is where the remaining handler cost sits.

## What discovery still pulls in

Run `HandlerRegistry().discover()` after importing `daemon.cli` and `daemon.server`. `mdformat` was never loaded by discovery (it is imported inside `format_markdown_text`, and no handler calls that), so the earlier statement that handlers import `mdformat` users was wrong. Six of the nine candidate modules were loaded by discovery before the review fixes:

| Module                                                        | Loaded by discovery | Why                                                                                                                     |
| ------------------------------------------------------------- | ------------------- | ----------------------------------------------------------------------------------------------------------------------- |
| `core.branch_inventory`                                       | yes, kept           | module-level import in `branch_sweep`, `branch_stop_guard`, `branch_creation`, `project_census` and others: runtime use |
| `utils.github_issue_validity`                                 | yes, kept           | `github_issue_assignment_guard`, `branch_reject_remote`                                                                 |
| `utils.workable_issues`                                       | yes, kept           | `idle_workable_issue_stop_gate`                                                                                         |
| `issue_report.upstream`                                       | yes, kept           | `issue_filing_gate` uses it on every filing command                                                                     |
| `issue_report.build`, `.assemble`, `utils.report_scrubbing`   | no longer           | were pulled by the `issue_report/__init__.py` eager re-exports; the package now re-exports lazily (PEP 562)             |
| `install.release_notes`, `install.repair_install`, `mdformat` | no                  | command-only, never loaded by discovery                                                                                 |

No handler change was needed: the four kept modules are used by enabled handlers or by the core modules they share, so they are not lazily importable without changing behaviour.

## Running daemon, before and after

`measure_daemon_memory.py peak` on a throwaway root (no tracemalloc; one cold outlier run per tree discarded):

| Stage (VmRSS KB)                              | origin/main      | this branch      |
| --------------------------------------------- | ---------------- | ---------------- |
| after imports (`daemon.cli`)                  | 54,160 to 54,164 | 51,304 to 51,320 |
| after config load                             | 92,776 to 92,780 | 92,244 to 92,972 |
| after controller initialised (handlers found) | 95,736           | 94,840 to 95,544 |

So a running daemon is lighter by about 0.9 MB (under 1%) at the settled point, not by the 2.3 MB the fresh-interpreter figure suggested.

## Regression test

`tests/unit/daemon/test_cli_import_footprint.py` asserts, in a fresh interpreter, that the command-only modules are not in `sys.modules` after importing the entry modules, and that `issue_report.build`, `.assemble`, `install.release_notes`, `install.repair_install`, `utils.report_scrubbing` and `mdformat` are still absent after handler discovery.
