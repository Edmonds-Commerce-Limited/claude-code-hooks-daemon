# Callout: a finished background command no longer holds a worktree

**Plan**: 00665
**Audience**: everyone

**`delete-branch` no longer refuses a voted branch because a background command once named its worktree** (issue #1126). The daemon keeps a record of each background command. For 24 hours that record counted as use of the worktree, although the command had ended, so a valid vote could run out first. The check now asks only what runs at this moment. A process holds the worktree when it works in it, has a file in it open, or names it in its command line or environment.

A record file that cannot be read no longer refuses either. A process table from which nothing could be read still does.
