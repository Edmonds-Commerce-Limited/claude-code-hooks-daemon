# Callout: the Stop path's git budgets follow host load, and the worktree line names the budget it ran out of

**Plan**: none (GitHub #767)
**Audience**: operators

For anyone running many worktrees or working on a busy host: two fixed time budgets bound the git work a stop does. The branch stop guard had 8 seconds, and the hourly worktree line had 1 second, inside which it also lists the remote. Under load, a large checkout ran out of both on most stops. The guard reported "some branches could not be judged", and the worktree line reported "remote unread (`git ls-remote` failed or timed out)" even when the remote answered a manual `git ls-remote` in under two seconds. Both budgets now start from the same idle-host base and lengthen with host load, up to 12 seconds for the guard and 3 seconds for the worktree line. Both ceilings stay inside the Stop chain's 20-second deadline. When the worktree line still runs out of time before the remote answers, it now names its own time budget and says that tells you nothing about the remote. The "failed or timed out" wording appears only when the remote itself failed. An idle host behaves exactly as before. Nothing you configure changes.
