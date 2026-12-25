# Callout: a failed git call is reported, not taken for an answer

**Plan**: 00672

**Audience**: client projects

**The hook scripts no longer take a failed `git` for "this repository has no origin" (issue #1175).** `.claude/init.sh` asks git for the origin to recognise the daemon's own repository. When git could not answer, for example because it refused a checkout with another owner, the failure was dropped. It is now printed with git's own message. Hooks keep working as before, and the advice to install the daemon says what is not known.

A PID file that exists but cannot be read now counts as unknown instead of as "no daemon is running".

The upgrade scripts follow the same rule:

- An upgrade stops, and changes nothing, when `.claude/hooks-daemon.yaml` is there but cannot be read. Before, it went on as if the project were not the daemon's own repository. A Python without a YAML module is no obstacle: the one key that is needed is then read from its line.
- An upgrade stops before it deploys anything when git cannot name the installed commit, or when the state snapshot cannot be made. A failed upgrade could not be rolled back then.
- A state snapshot counts as made only when every file of it was written. Before, a full disk or a file in the way of its folder still ended in "State snapshot created". A rollback now also reports a config file it could not put back. The same goes for a hooks folder whose scripts cannot all be listed.
- When git refuses the daemon's clone, for example because another user owns it, or the clone is damaged, the upgrade shows git's message. Before, it said that the folder is not a git repository.
- In a project whose path has a space, the snapshot left the hook scripts out, and a rollback did not bring them back. Both work now.
- When the daemon's version cannot be read, the upgrade goes on and shows the cause.
- When one of the checks around an installation fails, the installer prints the reason. Before, it could stop at that check without a word. The check that imports the daemon now has 60 seconds, not 5, because the first import from a fresh environment takes longer on a busy machine.
