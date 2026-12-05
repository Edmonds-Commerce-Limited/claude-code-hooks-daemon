# Callout: a jq filter in `gh api --jq` or `jq` is no longer read as a file name

**Plan**: 00474
**Audience**: operators

- **What was wrong.** `secret_file_guard` denied `gh api repos/o/r/actions/secrets --jq '.secrets[].name'` (R-SECRET-BASH-MENTION), because it read the jq filter `.secrets[].name` as a file name that matched a protected glob. A jq filter is a program, and no file of that name is opened.
- **What changed.** The value of `--jq`, `--jq=` or `-q` on `gh api`, and the filter operand of `jq` itself, are no longer judged as paths. The exemption is a whole-command allowlist: every option word in the command must be one the guard knows, and any unknown option, `jq -f`/`--from-file`, `jq -L`/`--library-path`, or a filter naming `import`, `include` or `modulemeta` (jq loads module files by name) keeps today's behaviour. Other gh commands are unchanged. Every file jq or gh reads is still checked: jq's file operands, `--slurpfile`/`--rawfile` files, `gh api --input` and `gh -F field=@file`. A filter inside a substitution, or one that follows a redirect, is still judged as before.
- **Action.** None. Commands that filter `gh api` or JSON output with a filter that merely contains a protected-looking name now run.
