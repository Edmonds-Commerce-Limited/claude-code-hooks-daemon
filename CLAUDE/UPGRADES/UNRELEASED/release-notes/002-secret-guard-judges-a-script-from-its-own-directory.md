# Callout: a new script that starts by changing to its own directory is judged, not refused

**Plan**: none (GitHub #739)
**Audience**: operators

For every project whose scripts open with `cd "$(dirname "${BASH_SOURCE[0]}")"` (or the `$0` spelling, or `script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"`): the secret guard no longer refuses to let such a script be written, or writes it only with a not-fully-judged warning.

The guard now reads `dirname "${BASH_SOURCE[0]}"` and `dirname "$0"` as the directory of the file being written, so the `cd` is judged like a literal one and the relative paths after it are resolved from that directory. A `$(cd DIR && pwd)` lookup runs in a subshell and no longer counts as moving the script. A relative path that reaches a protected file is still denied. A `cd` to a directory only known at run time is judged as before (GitHub #739).
