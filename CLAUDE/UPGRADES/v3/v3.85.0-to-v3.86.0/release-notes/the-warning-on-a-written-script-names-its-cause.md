# Callout: The warning on a written script says why it was not judged

**Plan**: 00672

**Audience**: client projects

**When the guard lets a written script pass without judging it in full, the warning now names the cause.** Until now several causes shared one sentence, "placing its words raised an error", which read like a crash of the guard.

- a path through the process's own view: the warning says that such a path cannot be placed
- a link scan that ran out of time or size: the warning says so
- any other limit that was reached: the warning names the limit

Only an unexpected error in the guard itself is still called an error. What is allowed and what is refused does not change.
