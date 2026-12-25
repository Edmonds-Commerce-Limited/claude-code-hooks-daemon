# Callout: a search pattern after a double dash is text

**Plan**: 00672
**Audience**: everyone

**`make | grep -E -- 'ok|: .*detail|FAIL'` is no longer refused** (issue #842). The secret guard took `--` for an option with a value, so the quoted pattern behind it was judged as a file pattern.

It holds for `grep`, `egrep`, `fgrep`, `rg` and `awk`. An unquoted pattern, and a protected file named behind `--`, are still refused.
