# Task 2.8 watch-index evidence

Scripts from the frozen inotify watch-index attempt (branch `perf-secret-link-index`). They're kept for the next approach to hot spot 3.

| File            | What it does                                                                                                                                                                                                                     |
| --------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `bench_link.py` | Times the secret-file guard's `matches()` on `grep -R x .`, `find . -type f -exec cat {} +` and `find -L . -type f -exec cat {} +`, warm, reporting p50 and p95. Use it to measure any later approach against the same baseline. |
| `mk_tree.py`    | Builds the synthetic tree of about 40,000 directories that the benchmark runs on.                                                                                                                                                |

The security reviews' reproduction scripts were removed from the public branch. The reports are in `../../subagent-reports/261212-security-review-link-watch.md` and `../../subagent-reports/261212-security-review-2-link-watch.md`.
