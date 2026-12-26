# Callout: A clone directly in scratch can be removed

**Plan**: 00672

**Audience**: everyone

**`hooks-daemon scratch remove-clone <path>` also takes a clone that lies directly in `untracked/scratch`, beside the time-limit folders (issue #1113).** The cleanup never moves an entry with a git repository into a time-limit folder, so clones from before those folders stayed there. The name of such an entry holds no time, so the clone counts as expired once nothing in it was written for 6 hours. Every other check is the same: it is deleted only when nothing would be lost and nothing uses it.

The session start counts and names these entries too, a day after their last use.
