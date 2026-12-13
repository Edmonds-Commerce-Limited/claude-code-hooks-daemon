# Callout: delete-branch deletes the proven names of a mixed list

**Plan**: 00665
**Audience**: everyone

`delete-branch a b c` (local, not `--remote-only`) used to refuse the whole list when one name was refused. It now behaves as the remote path already did: every name the guard proves safe is deleted, and each refused name is printed with its reason.

The exit code is 1 when any name was refused, and 0 only when every name was deleted. A list in which every name is refused deletes nothing. `--dry-run` classifies the same way, deletes nothing, and exits 1 when any name would be refused.
