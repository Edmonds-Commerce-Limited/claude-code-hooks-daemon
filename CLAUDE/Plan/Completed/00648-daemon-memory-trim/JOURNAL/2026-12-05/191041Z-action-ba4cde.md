## 19:10 · action · — — Task 2.5 done; plan complete

Plan complete.

- PR #445 merged (ee485c871): the nitpick pseudo-event's first read after a restart scans the transcript backwards to the first record at or after the daemon start and parses only from there, under a per-session lock. Review fixes: a lock per session, no backward scan when the first record is already after the start, the timestamp-order assumption stated, release note 198 corrected, tests for CRLF, an equal timestamp and an unterminated last line. CI's semgrep failure came from a test #441 brought in; it was fixed on #442 and #444 and reached #445 by merging main.
- Live re-measure: 389 MiB just before the restart onto #445; 117 MiB after it; 139 MiB (peak 139) at 14 minutes. Before #445 the same age read 371 MiB (peak 389).
- Decided: `merge_qa_report`'s first-use cost (about 15 MB, then about 2.5 MB per merge) stays in process.
- Sweeps 50-53 removed the merged branches of #442, #444 and #445. #444's local worktree was held once by the 60-minute quiet window and removed by the next sweep.
