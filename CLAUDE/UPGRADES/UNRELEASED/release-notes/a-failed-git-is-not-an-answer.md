# Callout: a failed git call is reported, not taken for an answer

**Plan**: 00672

**Audience**: client projects

**The hook scripts no longer take a failed `git` for "this repository has no origin" (issue #1175).** `.claude/init.sh` asks git for the origin to recognise the daemon's own repository. When git could not answer, for example because it refused a checkout with another owner, the failure was dropped. It is now printed with git's own message. Hooks keep working as before, and the advice to install the daemon says what is not known.

A PID file that exists but cannot be read now counts as unknown instead of as "no daemon is running".

The upgrade scripts follow the same rule:

- An upgrade stops, and changes nothing, when `.claude/hooks-daemon.yaml` is there but cannot be read. Before, it went on as if the project were not the daemon's own repository. A Python without a YAML module is no obstacle: the one key that is needed is then read from its line.
- An upgrade stops before it deploys anything when git cannot name the installed commit, or when the state snapshot cannot be made. A failed upgrade could not be rolled back then.
- When the daemon's version cannot be read, the upgrade goes on and shows the cause.
