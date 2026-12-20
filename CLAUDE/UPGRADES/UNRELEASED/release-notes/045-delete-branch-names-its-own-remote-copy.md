# Callout: `delete-branch` says when a branch's own remote copy holds its tip

**Plan**: none (GitHub #817)
**Audience**: operators

`hooks-daemon delete-branch <name>` refused a local branch whose tip was identical to its live remote copy with "neither merged into the default nor held by a live remote branch", then listed its files as "content found only here". Both read as if the work existed nowhere else. The refusal itself is unchanged: a branch's own remote copy is deliberately never counted as a holder (a test pins it), so only another live remote branch can prove a local delete. What changed is what the command tells you.

- **The refusal says "another".** The text is now "not held by another live remote branch", so it no longer reads as "no remote copy exists".
- **A live own copy is named.** When `ls-remote` shows `<remote>/<name>` at the branch tip, or ahead of it when that newer commit is present locally (fetch first), the verdict says that copy holds the tip but is not counted as a holder. This is read from the live remote, so a stale remote-tracking ref does not hide it. A branch that is ahead of its remote copy, or whose remote copy is gone, is not named.
- **The file listing is true.** Files absent from the default but present on the own remote copy are listed as "not in the default, but also on its own remote copy" instead of "content found only here". A branch no remote holds keeps the old listing.

Nothing about what may be deleted changed. To remove such a branch, merge it, have another live remote branch hold it, or use the no-value route (`branch-reject request`). Whether a branch's own live remote copy should prove its local delete is a design decision for the owner.
