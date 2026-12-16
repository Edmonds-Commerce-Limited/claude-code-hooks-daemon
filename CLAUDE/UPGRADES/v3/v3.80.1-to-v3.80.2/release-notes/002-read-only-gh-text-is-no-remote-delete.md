# Callout: read-only gh statements and gh text in a search pattern are no longer judged as remote deletes

**Plan**: 00474
**Audience**: operators

For every project that runs the destructive-git handler: the remote-delete rule (R-GIT-PUSH-DELETE-REMOTE) no longer refuses a command only because it holds a `gh` word next to a trigger word.

Before, any command line with a `gh` word and a trigger word that was not exactly one simple `gh` command was refused. That caught a loop or a list whose `gh` statements only read (a GET of a literal endpoint, `gh pr checks`, `gh issue view`), and a `grep` whose quoted pattern named `gh` commands. Such a command is now read statement by statement: a read-only `gh` statement, and a statement of a data-only program such as `grep`, `jq`, `cat` or `echo` over quoted text, are no delete. A shell, an interpreter, a wrapper, a substitution, a redirect, or a pipe into anything but a data-only program still gets the strict refusal. The other direction changed too: `gh release delete --cleanup-tag` deletes a tag in the remote, and is now refused; `gh release delete` without it removes only the release and is unchanged (GitHub #757).
