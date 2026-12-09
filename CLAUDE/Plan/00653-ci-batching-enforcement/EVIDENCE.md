# Evidence: per-ticket CI load, 2026-12-09

Source: `gh pr list --state all --limit 40` and `gh run list --limit 100`. The 100
runs span 10:32 to 15:24 UTC, so the figures below cover that window only.

| Measure                                                 | Value                               |
| ------------------------------------------------------- | ----------------------------------- |
| Pull-request branches with CI in the window             | 14 (13 per-ticket, plus batch #615) |
| QA runs on `pull_request`                               | 25                                  |
| Release gate runs on `pull_request`                     | 25                                  |
| Runs caused by follow-up pushes (25 minus 14)           | 11 per workflow, 22 in all          |
| QA `pull_request` runs cancelled (superseded by a push) | 11 of 25                            |
| Most QA `pull_request` runs at once                     | 8 (11:59 UTC)                       |
| QA runs on `push` to main (one per merge)               | 12                                  |

Worst cases: #594 had 4 QA runs, #591 and #600 had 3 each.

**Batched shape**: the same 13 tickets as one `batch/*` pull request need one QA
and one Release gate run (plus one per genuine batch fix), and one push run on
main when it merges. That is about 4 runs where the per-ticket shape used 62
(25 + 25 + 12; CodeQL runs are not counted here).
