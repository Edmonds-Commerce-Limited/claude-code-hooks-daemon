# Callout: mkplan stops at a repository git cannot use

**Plan**: 00672

**Audience**: client projects

**`mkplan.bash` stops when the project's own `.git` is damaged, instead of working in the repository around the project (issue #1148).** Git passes over a `.git` it cannot use and answers for the next repository above it, without a message. The script then took its plan number from there and advanced that counter, and `--resolve-conflict` staged the journal file there.

All its modes now name the `.git` in question and stop before they write anything. `--resolve-conflict` also leaves a file as it is when the repository ignores it, because the result could not be staged.

**Nothing changes** for a project with a working repository, and for one kept in a subfolder of its repository.
