# Callout: the worktree prune now checks every registration git itself would prune

**Plan**: 00665
**Audience**: operators

The hygiene run's prune of worktree registrations used to check for unique commits only the registrations whose folder was missing. Git also prunes a registration whose folder is kept but whose `.git` file is gone, and one whose `gitdir` file is missing, empty or invalid. The run now asks git (`git worktree prune --dry-run --verbose`) which registrations it would prune, checks each of them for commits that nothing else keeps reachable, and leaves in place, locked for the length of the run, any that hold such a commit or cannot be fully read. It asks git again immediately before pruning, and prunes nothing that round when git names a registration this run did not check or when git's answer cannot be understood; the next run retries.
