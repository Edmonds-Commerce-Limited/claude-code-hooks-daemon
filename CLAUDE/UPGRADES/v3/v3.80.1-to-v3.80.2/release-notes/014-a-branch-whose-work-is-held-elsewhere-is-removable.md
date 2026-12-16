# Callout: a branch whose work is held on another surviving ref can now be removed

**Audience**: operators

`delete-branch`, `branch-sweep --clean` and the remote-delete proof now accept a second kind of evidence, called `superseded`: every commit of the branch that the remote default lacks has a patch-equivalent (as `git cherry` judges it) on another ref that is on the remote, a pushed branch, the default itself or a pushed tag. The branch is then removable, because the work survives, and the removal names the ref(s) that hold it (reported as issue #628). Before, a branch cherry-picked onto another branch, or onto the default after the fact, was refused as unmerged.

The proof is not circular: a holder is never the branch itself, never a name removed in the same pass (two branches holding each other's work clear neither), and never a local-only ref; its local copy must equal its live tip. One commit with no equivalent refuses. A merge commit is covered only when a holder contains it, since `git cherry` skips merges. A branch checked out in a worktree is still proven only by the default or a declared integration line. A remote delete held only by a tag is refused (delete it locally); squash merges still prove nothing.
