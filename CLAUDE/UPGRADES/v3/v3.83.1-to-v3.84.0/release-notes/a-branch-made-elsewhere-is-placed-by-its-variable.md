# Callout: a branch made elsewhere is placed by its variable

**Plan**: 00672
**Audience**: everyone

**`S=clones; git -C "$S/other" branch topic` is judged as a branch in that other repository (issue #1078).** `branch_creation_guard` did not read a variable the command sets itself, and counted this project's branches instead. Where it cannot tell the folder, for example with a variable from outside the command, it still counts this project's branches, and a refusal now says so and asks for the path written out.
