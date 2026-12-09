# Callout: the hooks-daemon CLI now has a --version flag

**Plan**: 00474
**Audience**: everyone

`hooks-daemon --version` prints the installed daemon version (for example `claude-hooks-daemon 3.78.0`) and exits 0. It reads the same version the rest of the daemon uses, so it reports what is installed rather than what the config asks for.
