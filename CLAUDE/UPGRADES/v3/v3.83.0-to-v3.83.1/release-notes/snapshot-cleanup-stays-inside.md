# Callout: The snapshot cleanup deletes only snapshots

**Plan**: none (GitHub #1177)
**Audience**: operators

**The upgrade's cleanup of old snapshots no longer deletes anything but snapshots** (issue #1177). In earlier releases a project path with a space, a tab, a line break or one of the characters `[`, `]`, `?`, `*` could lead it to other folders.

- **What could be lost:** for a project in `/srv/my project`, a folder `/srv/my` with everything in it. For a project in `/srv/proj[1]`, the upgrade snapshots of a project in `/srv/proj1`.
- **When:** at the end of an upgrade, once there were more than three snapshots. That is the fourth upgrade at the earliest.
- **Upgrading to v3.83.1 is safe in such a path.** The upgrade runs the cleanup of the version it installs. An upgrade to an older version still has the fault.
- **If you have upgraded in such a path before,** check whether the folder named like the first part of the path is still there. The daemon keeps no copy of what was deleted.
- **In a path without these characters** the cleanup was right, and nothing changes.
