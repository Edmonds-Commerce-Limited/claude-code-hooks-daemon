# Callout: a worktree holding the same session as the main checkout is evacuated into the main directory, not refused

**Plan**: 00646
**Audience**: client projects

- **What changed.** A session started in both a worktree and the main checkout has two session directories (`s-<UTC>-<sessionid>`) with different timestamps. Worktree evacuation used to refuse such a worktree for ever ("the main checkout already holds ... for this session"). The worktree session's children are now archived into the main checkout's existing directory for that session id, and restore puts them back there once the worktree is gone.
- **Safe.** The existing directory's manifest is never replaced. A child whose name is already in the existing directory refuses the worktree, naming both paths; nothing is overwritten or renamed. A different session id still gets its own directory as before.
