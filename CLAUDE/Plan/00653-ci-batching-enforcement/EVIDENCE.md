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

## How to count (the promotion criteria's numbers)

Run these for each window the promotion decision covers, with `D` set to the window's start date. `gh run list --limit` caps the result, so raise the limit if a count lands exactly on it.

```bash
D=2026-12-11
# QA runs on pull requests: total, distinct branches, cancelled (superseded by a push)
gh run list --workflow qa.yml --event pull_request --created ">=$D" --limit 500 \
  --json headBranch,conclusion \
  --jq 'length as $n | (map(.headBranch)|unique|length) as $b
        | (map(select(.conclusion=="cancelled"))|length) as $c
        | "\($n) runs, \($b) branches, \($c) cancelled"'
# Release gate runs on pull requests
gh run list --workflow release-gate.yml --event pull_request --created ">=$D" --limit 500 --json conclusion --jq length
# QA runs on push to main (one per merge)
gh run list --workflow qa.yml --event push --branch main --created ">=$D" --limit 500 --json conclusion --jq length
# Merged pull requests (the per-ticket denominator)
gh pr list --state merged --search "merged:>=$D" --limit 200 --json number --jq length
```

**CI runs per merged pull request** = (QA pull-request runs + Release gate pull-request runs + QA push runs) / merged pull requests. The criterion compares this with the batched shape's figure, about 4 runs per batch.

The handler's own outcomes come from the daemon log (`bin/hooks-daemon logs`). Count lines naming `R-CI-BATCH-PR-CREATE` (denies), `CI-URGENT` (escape uses, each with its reason) and `UNKNOWN-VERDICT ci_batching_guard` (`gh` unreachable, failed open).

### Second measurement, before the handler is merged

Window from 2026-12-11 00:00 UTC to 2026-12-12 04:40 UTC, measured with the recipe above:

| Measure                              | Value |
| ------------------------------------ | ----- |
| QA runs on `pull_request`            | 86    |
| QA `pull_request` runs cancelled     | 45    |
| Branches with QA `pull_request` runs | 19    |
| Release gate runs on `pull_request`  | 86    |
| QA runs on `push` to main            | 17    |
| Merged pull requests                 | 17    |
| CI runs per merged pull request      | 11.1  |

Every pull request in this window was per-ticket, because the guard was not yet on main.
