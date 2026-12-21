# Callout: a failed integration branch can be parked as superseded by its topic

**Plan**: none (GitHub #1012)
**Audience**: operators

For projects that integrate a topic branch through a separate `ci/` branch: `branch-park <branch> --reason 'superseded ...' --superseded-by <ref>` proves the claim before parking. It refused any superseding ref in the branch's own history, so a `ci/` branch holding merges of its topic onto the default branch could not be parked as superseded by that topic. When such a merge failed CI and a later merge on top of it was refused by the project's push gate, the failed attempt stayed in the open pool, and with the open pool at its cap the merged pool refused the fresh `ci/` branch that would replace it.

The proof now asks whether parking would lose anything. With the branch configuration loaded, as `branch-park` always has it, a ref in the branch's own history supersedes it when every commit on the branch that is on neither that ref nor the default branch is either a two-parent merge whose tree is exactly what git makes of its parents, or a commit that changes nothing, such as an earlier park. A merge with a conflict resolution or any hand edit, a real commit, a ref at the branch tip, and an octopus merge are still refused, each with its own reason. Parked, the failed attempt leaves the open pool, so its replacement can be created.
