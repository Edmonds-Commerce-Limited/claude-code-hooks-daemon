## 14:57 · finding · — — Ceiling and Stop poll merged; live climb not reproduced by the replay

Merged to main, each followed by a daemon restart on the merged tree:

- Task 3.1 (RSS ceiling): PR #435, merge c6515e658. Status now shows the ceiling (768 MiB). Two CI-only failures were fixed on the way: the forwarder snippet imported `tempfile`, outside its declared import set (it now opens the resend file with `O_EXCL`, mode 0600), and one wall-clock bound was only partly load-scaled.
- Task 2.2 unit (b) (Stop poll and untraced RSS): PR #440, merge 4d9cab45b. RSS after restart 111 MiB.

Finding: the live `/workspace` daemon, restarted at 114 MiB on c6515e658, read 225 MiB RSS with a 391 MiB peak 11 minutes later. The replay plateau (116.3 MB to 5,000 events) does not cover what ran in those minutes: a `git merge` whose PostToolUse chain overran its 20 s dispatch budget (merge-qa-report, which runs the plan and docs QA sweeps, among the unfinished handlers) and a `branch-sweep --apply` from the CLI. Not attributed yet; recorded as Task 2.5, so the plan stays In Progress. The ceiling would recycle this daemon at 768 MiB, so it is bounded, but the peak is about three times the start.
