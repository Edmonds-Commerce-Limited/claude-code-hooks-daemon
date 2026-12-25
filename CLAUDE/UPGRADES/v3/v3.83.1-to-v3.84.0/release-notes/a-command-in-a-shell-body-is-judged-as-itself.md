# Callout: a command inside `bash -c` gets the verdict it gets on its own

**Plan**: 00672
**Audience**: everyone

**`bash -c 'rm FILE'`, `ls`, `git add` or a redirect that only names a quarantined artefact is allowed, as it is without the shell around it** (issue #1090). `quarantine_artefact_read_guard` read the whole text behind `-c` as a file name of the outer command and refused it. A command that reads the artefact is still refused in every form.

**The options before `-c` are read as bash reads them.** In `bash -euo pipefail -c '...'` the word `pipefail` was taken for a script, so the text behind `-c` was not read as commands. This guard and `write_protected_paths` now see it. Expect a refusal where such a text holds a command they refuse.
