# Callout: a leading environment assignment no longer hides a trusted secret consumer

**Plan**: 00272
**Audience**: everyone

`NAME=value ansible-playbook ... --vault-password-file <path>` was denied, although the same command without the assignment is allowed: the guard read the assignment as the command word. Plain leading assignments are now looked past, as `time` and `!` already were, so the trusted-consumer exemption holds. An assignment whose value is itself a protected path, or one holding a quote, `$`, backtick or backslash, still withholds it (GitHub #728).
