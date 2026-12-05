# Callout: `branch-sweep` now evacuates scratch entries that hold hard-linked files

**Plan**: 00474
**Audience**: operators

- **What changed.** A scratch entry holding a file with more than one hard link was refused for evacuation, which kept its worktree for ever. The usual cause is a local `git clone` inside the entry: git hard-links the clone's object files to the source repository. The sweep now archives such a file by content, as a regular file, and a restore gives a regular file with identical bytes. Removing one name of a hard-linked file deletes nothing, because the other name keeps the data; only the shared inode becomes separate inodes after a restore.
- **What did not change.** The archive is still verified with `tar --compare` before anything is removed, and removal still re-checks the file's link count, times and size, so a change made through the other name between the steps stops the removal. Special files, extended attributes and foreign owners are still refused. The archive code now accepts a set of protected files whose hard links are never archived; nothing fills that set from the project's protected-file patterns yet, so it is empty in a real run.
- **What to do.** Nothing. A worktree kept for this reason is evacuated at the next `branch-sweep --clean --apply`.
