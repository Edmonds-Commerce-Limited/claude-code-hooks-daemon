# Callout: text you hand to `gh` is no longer read as a git command

**Plan**: 00672
**Audience**: everyone

**A title or a body that only quotes a command is published, not refused.** Three false refusals of the destructive git guard are gone (issues #735, #737 and #757):

- **Escaped backticks in a double-quoted `--body` or commit message.** `` gh pr create --title "x" --body "Runs \`test -d x\` first" `` was refused as a remote branch delete. Bash prints an escaped backtick as it stands, so the body is text.
- **A `--title` that quotes a git command**, also behind `timeout` or taken from a variable the command sets.
- **A `gh api` text field filled from a file**, `-f body="$(cat note.md)"`.

A backtick or `$( )` that bash does run in such a text is still judged, and so is a real command beside it.
