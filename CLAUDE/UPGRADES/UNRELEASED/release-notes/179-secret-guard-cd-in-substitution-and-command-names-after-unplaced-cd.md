# Callout: secret_file_guard no longer denies a cd operand or a bare command name after a cd it cannot place

**Plan**: 00474

**Audience**: operators

- **What was wrong.** In a project whose link scan cannot finish (a large tree), `for r in $LIST; do (cd d/$r && pwd); done` was denied as "where this command's paths lead could not be worked out", although no protected path was involved. After any move the guard could not place, every relative word of the command was a finding, the `cd` operand and the command name (`pwd`) included, and the message named neither.
- **What changed.** (1) After a move that could not be placed, the `cd` operand itself, a bare command name, the `for NAME in` syntax and a lone `$VAR` are no longer findings: they are not paths the shell opens. A word is exempt only if EVERY occurrence of it in the command is of that kind; a quoted, redirected or glued spelling of it (`"key"`, `<key`, `key>/dev/null`) is a read, so is any argument, and so are the words of a `for` list. (2) When a word is denied for this reason the message names that word and says a `cd` could not be placed, instead of the generic "could not be worked out" text.
- **Here-docs.** The exemption never applies in a command that contains a here-doc (`<<`, not `<<<`): its body is read by the command one name per line, so every word is judged as a read.
- **Unchanged.** A read of a protected path after `cd $VAR`, `cd` inside `$( )`, or through a glob or link is still denied. A `cd` read out of a quoted substitution (`echo "$(cd d && pwd)"`) is still treated as a computed move, because its quotes are lost and its target may be mis-split, so it is still denied while the link scan cannot finish. A word read after a move past the directory cap, or resolved through a link, is judged as before.
