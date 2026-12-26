# Callout: A refused remote delete prints the question to ask

**Plan**: 00672

**Audience**: client projects

**When `delete-branch --remote-only` refuses an unmerged branch, it prints the exact question that asks a human for the delete, with the words the answer has to use (issue #860).** Until now the accepted words were named only after a human had answered with others.

A full stop, a comma, an exclamation mark or quotes around an accepted answer no longer matter. A longer answer such as "yes, but wait" is still refused, and so is "yes?".
