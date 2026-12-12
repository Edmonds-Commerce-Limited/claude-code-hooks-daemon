# Callout: the daemon never commits CLAUDE.md

**Plan**: 00660
**Audience**: operators

Issue #648. A restart that changed the generated `<hooksdaemon>` block used to commit CLAUDE.md on the main checkout's branch under "Auto: hooks daemon regenerated CLAUDE.md handler guidance". That left local `main` ahead of its remote with a commit nobody reviewed, and branches cut from it carried the stray commit. The auto-commit is gone: no daemon code path commits CLAUDE.md.

What a restart does now depends on where the main checkout is. On a home branch in the default `branches.mode: feature-branch`, the block is not written; a stale block is reported at SessionStart, naming `regenerate-docs` to run on a work branch (there, commit the result with your work). On a home branch in `single-branch` mode and on any work branch, the block is written into the working tree uncommitted, and SessionStart says to commit it with your work rather than revert it. A linked worktree is unchanged: left alone at start-up, written uncommitted by `regenerate-docs`. A detached HEAD or an unresolved home is never written.

An uncommitted CLAUDE.md follows a checkout, so a block written on a work branch can be carried onto home. SessionStart then says not to commit it there: switch back (for example `git switch -`) and commit it on the work branch. The notice never suggests discarding the file, since it may hold your own edits; it appears only while the working tree's block differs from the one in `HEAD`. While it is dirty, `git pull` can refuse if upstream touched the file, and a `git checkout` to a branch whose CLAUDE.md differs is refused; commit it on the work branch first.

`branches.home_commit` is deprecated and has no effect. It still loads, so existing configs keep working, and setting it logs a deprecation notice; delete it. Details: `docs/guides/CONFIGURATION.md`, `branches.home`.
