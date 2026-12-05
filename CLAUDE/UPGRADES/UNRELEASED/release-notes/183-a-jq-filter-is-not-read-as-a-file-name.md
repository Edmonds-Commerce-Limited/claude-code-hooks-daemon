# Callout: a jq filter in `gh --jq` or `jq` is no longer read as a file name

**Plan**: 00474
**Audience**: operators

- **What was wrong.** `secret_file_guard` denied `gh api repos/o/r/actions/secrets --jq '.secrets[].name'` (R-SECRET-BASH-MENTION), because it read the jq filter `.secrets[].name` as a file name that matched a protected glob. A jq filter is a program, and no file of that name is opened.
- **What changed.** The value of `gh --jq`, `--jq=` and `-q`, and the filter operand of `jq` itself, are no longer judged as paths. Every file jq or gh reads is still checked: jq's file operands after the filter, the `-f`/`--from-file` file, `--slurpfile` and `--rawfile` files, `gh api --input` and `gh -F field=@file`. A filter inside a substitution, or one that follows a redirect, is still judged as before. A filter that contains `import` or `include` (jq loads module files by name), and any `jq -L`/`--library-path` command, is still judged as before. `--jq`/`-q` is honoured only on `gh api` or a gh command that carries `--json`, so `gh gist create -d -q <file>` is still checked.
- **Action.** None. Commands that filter GitHub or JSON output with a filter that merely contains a protected-looking name now run.
