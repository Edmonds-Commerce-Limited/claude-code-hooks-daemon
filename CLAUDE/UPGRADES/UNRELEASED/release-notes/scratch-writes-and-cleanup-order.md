# Callout: the session scratch directory passes a session-id pattern, and cleanup no longer waits for a count

**Plan**: 00672
**Audience**: everyone

**A project whose `sensitive_content` patterns match session ids can now write into the scratch directory the daemon announces** (issue #1141). The name of that directory holds the session id, so every `Write` into it was refused for "the file path of this write". The daemon chose that name, so the path check leaves it out. It leaves out only the current session's own directory: a session id in a file name, in the text, or in another session's directory is still refused.

**Expired scratch is removed before the automatic cleanup counts finished worktrees** (issue #1142). That count walks the files of each finished worktree only to name a number in a message. In a repository with many of them it kept one core busy for minutes, and expired scratch waited for it. It now runs last and stops after 20 seconds in all. When it stops early, the number in the message is a lower bound; `hooks-daemon worktree-reap --reap --whole` judges every worktree as before.
