# Callout: The worktree document describes one daemon, the main checkout's

**Plan**: 00672
**Audience**: everyone

`CLAUDE/core/Worktree.core.md` no longer tells the reader to install, start, restart or stop a daemon inside a worktree, which has not been possible since v3.80.14. It now says which guards apply to a session depending on where it was started, that daemon commands run from the main checkout, and what to do about a daemon process an older version left behind (GitHub #1030). If your own documents or agent prompts repeat the old steps, take them out.
