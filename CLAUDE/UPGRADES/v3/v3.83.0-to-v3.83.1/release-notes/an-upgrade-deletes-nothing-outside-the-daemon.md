# Callout: An upgrade deletes nothing outside the daemon

**Plan**: none (GitHub #1177)
**Audience**: operators

**An upgrade no longer deletes anything outside the daemon's own folder** (issue #1177). In earlier releases a project path with a space, a tab, a line break or one of the characters `[`, `]`, `?`, `*` could lead two of its cleanups to other folders.

- **What could be lost:** for a project in `/srv/my project`, a folder `/srv/my` with everything in it. For a project in `/srv/proj[1]`, the upgrade snapshots of a project in `/srv/proj1`.
- **When, for the old snapshots:** at the end of an upgrade, once there were more than three snapshots. That is the fourth upgrade at the earliest.
- **When, for outdated venvs:** only with a tab or a line break in the path, from v3.70.0 on, at any upgrade that found an outdated venv.
- **Upgrading to v3.83.1 is safe in such a path.** The upgrade runs the cleanups of the version it installs. An upgrade to an older version still has the fault. So does starting the installed `scripts/upgrade_version.sh` by hand: it runs its own cleanups first. Use `/hooks-daemon upgrade` or the commands in the release notes.
- **If you have upgraded in such a path before,** check whether the folder named like the first part of the path is still there. The daemon keeps no copy of what was deleted.
- **In a path without these characters** the cleanups were right, and nothing changes.
