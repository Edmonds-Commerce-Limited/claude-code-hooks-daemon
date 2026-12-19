# Callout: `gh alias list` and a message piped to teamchat are no remote branch delete

**Plan**: none (GitHub #757)
**Audience**: operators

`destructive_git` refused two harmless shapes as R-GIT-PUSH-DELETE-REMOTE, because the word `alias` counts as a sign that a `gh` command might delete a branch:

- **`gh alias list` is allowed.** It only prints the alias config. `gh alias set`, `import` and `delete` are still judged as before, because an alias can expand to a delete.
- **A message piped to teamchat is allowed.** In `printf '%s\n' '<text>' | teamchat say ...`, also behind `timeout <duration>`, teamchat reads its input as message text and runs nothing, as it already did for a heredoc body. Text that names `gh` and `alias` inside such a message no longer reads as a command. A pipe into a shell or any other program that may run its input is refused as before.
- **The refusal names what it read.** A command refused because it could not be read as a plain `gh` command now says which trigger it carried (for example, the command carries `alias`), so a false positive can be diagnosed.

The `for` loop of `gh api` job reads reported on #757 was already allowed in v3.80.7.
