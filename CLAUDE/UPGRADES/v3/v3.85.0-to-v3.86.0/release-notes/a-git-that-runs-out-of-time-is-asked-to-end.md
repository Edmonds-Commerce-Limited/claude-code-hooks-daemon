# Callout: A git command that runs out of time is asked to end first

**Plan**: 00672

**Audience**: everyone

A git command of the daemon that may write to the repository and runs out of time is now asked to end, and is stopped only when it does not. Only a `git diff` was treated this way before.

When a branch or ref cannot be deleted because a lock file is in the way, the message names the file, says how old it is and what to rule out before removing it. The daemon never removes a lock file itself.
