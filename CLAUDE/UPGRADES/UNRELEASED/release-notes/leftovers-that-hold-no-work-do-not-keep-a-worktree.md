# Callout: leftovers that hold no work do not keep a done worktree

**Plan**: 00665
**Audience**: everyone who cleans up worktrees

**`worktree-reap --reap --whole` now removes a done worktree whose loose files lose nothing** (issues #1073, #644). Until now any changed or untracked file kept it. Three kinds no longer do:

- a plain file whose exact content a commit of a local branch, or of the branch it was merged into, holds at the same path;
- the `untracked/.gitignore` that the daemon writes itself, with exactly its text;
- a change only inside what the daemon generates: the marked block of `CLAUDE.md`, or `.claude/HOOKS-DAEMON.md` with its generated header.

Everything else keeps the worktree as before, and one changed byte is enough. That covers a staged change, a changed file mode, a link, the same content at another path, and a commit that no branch holds. With one such file present, nothing is touched.

The removal is still never forced: the loose files are put back or deleted first, and `git worktree remove` then checks the tree itself.

**A worktree inside another worktree is judged first.** When it is done, both go in one run. When it is not, the outer one stays and the line names the inner one.

**Files the daemon makes do not start the waiting time again.** Its session folders and its ignore file no longer count as somebody writing in the worktree.

The refusal of a plain `git worktree remove` and the keep line of the plain reap name this route.
