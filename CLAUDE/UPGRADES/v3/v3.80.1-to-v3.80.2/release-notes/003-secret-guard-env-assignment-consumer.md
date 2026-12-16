# Callout: a leading environment assignment no longer hides a trusted secret consumer

**Plan**: 00272
**Audience**: everyone

`NAME=value ansible-playbook ... --vault-password-file <path>` was denied, although the same command without the assignment is allowed: the guard read the assignment as the command word. Plain leading assignments are now looked past, as `time` and `!` already were, so the trusted-consumer exemption holds (GitHub #728).

Some assignments still withhold the exemption:

- a name that can steer what runs or which secret is read: the `GIT_*`, `LD_*`/`DYLD_*` and interpreter-option families, `BASH_ENV`, `ENV`, `PATH`, `IFS`, the pager, editor and shell names, and the ansible names that load code, run an inventory or name another password source (`ANSIBLE_CONFIG`, the plugin, library, module-utils, roles and collections paths, `ANSIBLE_INVENTORY`, and the vault password and identity names). The list is `EXECUTION_STEERING_ASSIGNMENTS` in `utils/secret_file_matching.py`;
- a value that is a protected path, or holds one as a piece of a list or flag (split on `:`, `,`, `@` and `=`);
- a value holding a quote, `$`, backtick or backslash, or any of `;` `&` `|` `<` `>` `(` `)`, which could hide a second command in front of the consumer.
