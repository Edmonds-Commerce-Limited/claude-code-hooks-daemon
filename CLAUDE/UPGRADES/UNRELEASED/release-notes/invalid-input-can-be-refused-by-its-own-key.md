# Callout: `input_validation.strict_mode` refuses invalid hook input

**Plan**: 00672

**Audience**: everyone

The configuration guide and the example config offered `daemon.input_validation.strict_mode`, but nothing read it: only `daemon.strict_mode` had an effect (GitHub #1196). With `strict_mode: true` under `input_validation`, hook input that does not have the expected shape is now refused, without the wider effect of `daemon.strict_mode`, which also makes every handler that raises deny the call. Either key is enough, and `HOOKS_DAEMON_VALIDATION_STRICT` overrides both.

**If your config sets the key to `true` already**, for example because it began as a copy of the example, invalid input is refused from this release on. To keep the earlier behaviour, set it to `false`. What was only logged before stands in the daemon log as "Input validation failed".
