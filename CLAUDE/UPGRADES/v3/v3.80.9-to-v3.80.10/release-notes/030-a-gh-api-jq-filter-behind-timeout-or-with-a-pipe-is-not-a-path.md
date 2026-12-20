# Callout: a gh api jq filter behind timeout, or with a pipe in it, is not a path

**Plan**: none (GitHub #961)
**Audience**: operators

A read-only `gh api <endpoint> --jq '<filter>'` was refused as R-SECRET-BASH-MENTION in two cases: the call ran behind `timeout`, or the filter held a pipe or string interpolation. The deny named a jq path such as `.<list>[]`, whose name looked secret-like, as a secret-named file. Only the plain shape, with no wrapper and no pipe in the filter, was cleared.

- **A pipe or interpolation inside the quoted filter no longer ends the command early.** `--jq '.<list>[] | .name'` and `--jq '.<list>[] | "\(.name)"'` are read as one jq program. The same applies to the filter operand of `jq`.
- **`timeout` before `gh` or `jq` is read.** It is cleared with its own options (`-s`, `-k`, `--signal=`, `--kill-after=`, `--preserve-status`, `--foreground`, `-v`) and a duration. Any other wrapper, an unknown `timeout` option, and `eval` still leave the filter judged as a path.
- **Every file gh or jq reads is still judged:** `gh --input`, `gh -F field=@file`, jq's file operands, `-f`, `--slurpfile` and `--rawfile`, and a module a filter imports.

The same branch narrows the GitHub #938 change. A glob character inside quotes counts as literal only in quoted text glued to an option or assignment, holding no whitespace, separator or substitution (`--format='%G?'`). It also counts as literal when escaped outside quotes, or as the `?`/`*` of `$?`/`$*`. A glob in a quoted body some shell runs (`bash -c 'cat d/*'`, `echo 'cat d/*' | bash`) is still judged.
