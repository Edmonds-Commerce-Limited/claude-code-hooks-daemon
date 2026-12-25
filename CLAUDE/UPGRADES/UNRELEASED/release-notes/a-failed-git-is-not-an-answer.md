# Callout: a failed git call is reported, not taken for an answer

**Plan**: 00672

**Audience**: client projects

**The hook scripts no longer take a failed `git` for "this repository has no origin" (issue #1175).** `.claude/init.sh` asks git for the origin to recognise the daemon's own repository. When git could not answer, for example because it refused a checkout with another owner, the failure was dropped. It is now printed with git's own message. Hooks keep working as before, and the advice to install the daemon says what is not known.

A PID file that exists but cannot be read now counts as unknown instead of as "no daemon is running".
