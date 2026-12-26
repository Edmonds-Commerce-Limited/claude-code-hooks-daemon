# Callout: A removal refused because a remote could not be read says that

**Plan**: 00672
**Audience**: everyone

When work is held only by what was last fetched from a remote, and that remote cannot be
read at the moment, the refusal names the remote and asks for a retry. It no longer gives a
count of commits that would be lost (#795).
