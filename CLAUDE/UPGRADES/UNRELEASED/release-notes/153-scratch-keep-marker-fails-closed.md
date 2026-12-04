# Callout: the `.scratch-keep` guard denies a command it cannot read that names the marker

**Plan**: 00627
**Audience**: everyone

- **What was wrong.** R-SCRATCH-KEEP-MARKER follows a copy into a directory, an interpreter's code and a shell `-c` body statement by statement. Where that statement scan could not lex the command (ANSI-C `$'…'` quoting is the common case), it allowed the command, so a write of the marker hidden beside such text was not judged.
- **What changed.** A command the statement scan cannot lex is denied when it names `.scratch-keep`, as R-SCRATCH-CAP already does for its own scan. A command that does not name the marker is unaffected.
- **Cost.** The guard cannot tell a reader from a writer in text it cannot lex, so a read-only command naming the marker beside such text (`echo $'it\'s'; ls -la .scratch-keep`) is denied too. Split the unreadable part into its own command.
