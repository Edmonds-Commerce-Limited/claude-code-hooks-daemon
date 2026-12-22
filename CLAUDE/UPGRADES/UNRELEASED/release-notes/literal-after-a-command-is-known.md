# Callout: a literal assigned after a command in an `&&` chain is known to that chain (GitHub #1033)

**Plan**: none (GitHub #1033)
**Audience**: everyone

The guards could place a path built from a variable only when the assignment led the command (`O=<dir> && ... > $O/f`). If the assignment came after a command, as in `cd <dir> && O=<dir> && ... > $O/f`, the variable was unknown. `project_containment` then reported the target as not known until the command runs, and the quarantine artefact guard gave a give-up deny saying a path in the call could not be placed.

Now such a literal is known to the rest of its `&&` chain. A later part of the chain runs only if the assignment ran, and a pipeline in the chain (`... | tar -C $O`) is still inside that reach. The name stays unknown, as before, wherever the assignment may not have run:

- it is also read after a `;` or a newline;
- it is read after a `||` or a background `&`;
- it is read before the assignment.

A statement holding a braced `${NAME}` is still not read for assignments at all, so `cd <dir> && O=<dir> && ... > ${O}/f` stays unknown. Write `$O` there.
