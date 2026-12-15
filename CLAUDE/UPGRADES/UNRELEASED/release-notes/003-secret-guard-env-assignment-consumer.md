# Callout: a leading environment assignment no longer hides a trusted secret consumer

**Plan**: 00272
**Audience**: everyone

`NAME=value ansible-playbook ... --vault-password-file <path>` was denied, although the same command without the assignment is allowed: the guard read the assignment as the command word. Plain leading assignments are now looked past, as `time` and `!` already were, so the trusted-consumer exemption holds (GitHub #728).

Some assignments still withhold the exemption:

- a name that can steer what runs or which secret is read: the `GIT_*`, `LD_*`/`DYLD_*` and interpreter-option families, `BASH_ENV`, `ENV`, `PATH`, `IFS`, the pager, editor and shell names, and the ansible names that load code or name another password source. The list is `EXECUTION_STEERING_ASSIGNMENTS` in `utils/secret_file_matching.py`;
- a value that is itself a protected path;
- a value holding a quote, `$`, backtick or backslash.
