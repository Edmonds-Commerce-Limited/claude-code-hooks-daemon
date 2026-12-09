# Callout: destructive_git can allow a per-file discard of a project-declared generated file

**Plan**: 00474
**Audience**: everyone

A framework that rewrites a tracked file on every run (for example a generated configuration reference) left the checkout modified, and `git restore <file>` or `git checkout -- <file>` was denied without condition. The new `handlers.pre_tool_use.destructive_git.options.generated_paths` option takes a list of repository-relative paths or globs (empty by default, so nothing changes until a project opts in; it must be a list of strings, and any other value turns the allowance off with a logged warning). A restore, or a `checkout --` with no commit, is now allowed when every named path is one literal tracked regular file that matches the list. Patterns are anchored to the repository root, `*` and `?` stay within one path segment, a final `/**` covers a directory, and match-all patterns (`*`, `**`, `**/*`) are refused. Directories, globs, `.`, untracked files, chained commands, restores from another source, and anything under the scratch notes stay denied. Addresses issue 465.
