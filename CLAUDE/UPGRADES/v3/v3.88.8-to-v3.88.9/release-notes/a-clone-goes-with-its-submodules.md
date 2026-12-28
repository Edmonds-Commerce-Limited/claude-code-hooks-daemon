# Callout: `scratch remove-clone` takes a clone with submodules

**Plan**: 00672

**Audience**: everyone who removes finished clones with `scratch remove-clone`

A clone with submodules was always kept. Each submodule is now judged like the clone itself: its
commits, stashes and history against its own remote, its changed, untracked and ignored files, its
hooks and settings, and when git last wrote to it. When one of them holds something that is only
there, everything is kept and the reason names the submodule. A submodule that is checked out in a
linked worktree of the clone is not judged, so such a clone stays (GitHub #1135). Nothing to do.
