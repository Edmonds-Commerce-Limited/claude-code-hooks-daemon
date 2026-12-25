# Callout: An upgrade deletes nothing outside the daemon

**Plan**: none (GitHub #1177)
**Audience**: operators

**An upgrade no longer deletes anything outside the daemon's own folder** (issue #1177). In earlier releases a project path with a space, a tab, a line break or one of the characters `[`, `]`, `?`, `*` could lead two of its cleanups to other folders.

- **What could be lost:** for a project in `/srv/my project`, a folder `/srv/my` with everything in it. For a project in `/srv/proj[1]`, the upgrade snapshots of a project in `/srv/proj1`.
- **When, for the old snapshots:** when the installed `scripts/upgrade_version.sh` was started by hand, as the troubleshooting page describes it for a rollback, and there were more than three snapshots. A normal upgrade ends before this cleanup. Only in v2.7.0 to v2.9.0 did it run there too.
- **When, for outdated venvs:** at any upgrade that found an outdated venv, from v3.70.0 on, but only with a tab or a line break in the path.
- **Upgrading to v3.83.1 is safe in such a path** with `/hooks-daemon upgrade` or the commands in the release notes: they run the cleanups of the version they install. Do not start the `scripts/upgrade_version.sh` of an older version by hand there. With a tab or a line break in the path, do not go back to an older version either.
- **If you have upgraded or rolled back in such a path before,** check whether the folder named like the first part of the path is still there. The daemon keeps no copy of what was deleted.
- **In a path without these characters** the cleanups were right, and nothing changes.
