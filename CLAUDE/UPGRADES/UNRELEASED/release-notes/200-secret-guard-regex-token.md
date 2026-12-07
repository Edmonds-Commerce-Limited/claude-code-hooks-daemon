# Callout: a jq filter holding a regex such as `.*q` is no longer denied as a protected-path mention inside `$(...)` or after `do`/`then`

**Plan**: 00474
**Audience**: operators

`secret_file_guard` (R-SECRET-BASH-MENTION) read a regex inside a jq program as a shell glob that could expand to a protected name, whenever the jq program-position exemption could not place the command: inside a `$(...)` substitution, or after a compound-command keyword (`do`, `then`, `else`, `if`, `while`, `until`). Those two positions are now placed, so such a filter is a program, not a path. A real mention (a literal protected name, or a glob that can expand to one) is still denied, and so is a jq filter behind a wrapper (`timeout 5 jq`), `eval`, `bash -c` or a double-quoted substitution, which stay fail-closed.
