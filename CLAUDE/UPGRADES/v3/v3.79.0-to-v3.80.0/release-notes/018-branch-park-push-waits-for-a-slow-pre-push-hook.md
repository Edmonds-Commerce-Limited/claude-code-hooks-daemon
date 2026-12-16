# Callout: the branch-park push waits for a slow pre-push hook and names its timeout

**Plan**: 00665
**Audience**: everyone

`branch-park` pushes the park commit of a published branch. Git runs the repository's pre-push hook before it sends anything, and the push was limited to the 30 second fetch bound, so a hook that ran longer than that was killed and the push failed.

The push now has its own limit: 300 seconds, scaled up with host load to at most 900. When the limit is reached the report says so: `git push timed out (limit 300s before load scaling; a slow pre-push hook counts against it)`, with the park commit kept locally and the retry command `git push <remote> <branch>`. A timed-out push is never reported as a parked branch.
