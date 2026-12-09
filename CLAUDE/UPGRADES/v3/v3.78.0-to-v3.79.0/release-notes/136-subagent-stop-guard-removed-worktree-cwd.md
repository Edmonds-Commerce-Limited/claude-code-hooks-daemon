# Callout: a sub-agent that removed its own worktree is not held to the main checkout's dirt

**Plan**: 00474
**Audience**: everyone

A sub-agent whose `cwd` in the stop payload no longer exists (it removed its own worktree) is no longer refused its stop over uncommitted changes in the main checkout. Only the branches the touch recorder has for that sub-agent are judged, so a sub-agent with no recorded touches has nothing to hold, and its unpushed or merged branches are still reported and held. A `cwd` that exists but cannot be read, or one outside the repository, keeps the blocking behaviour. Addresses issue 540.
