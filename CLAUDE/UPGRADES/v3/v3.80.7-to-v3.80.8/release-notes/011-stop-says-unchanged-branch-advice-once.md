# Callout: branch advice on Stop, prompts and tool calls is said once per change

**Plan**: 00668
**Audience**: operators

Addresses #391, phases 1 and 2 of Plan 00668. This is the unmet Stop half of Plan 00656 R5 ("the pool warning appears once per change, not per call").

Before this change, every main-thread stop repeated the same advisory branch text even when nothing had changed:

- the "Branch left behind (advisory)" and "Branch handed over" lines, one per branch;
- the branch-pool warning block;
- the "UNREAPED BACKGROUND WORK" reminder, on the first stop and then every 10th.

On a seat with eleven open branches that came to about 3,400 characters on every stop.

**Now:**

- **Branch lines and the pool warning:** recorded per session and per agent in the stop guard's state. A stop that would say exactly what this session was last told says none of it. Any change (a new branch, a changed verdict, a pool count or level change) says the whole set once. When the set empties, the record is cleared, so pressure that returns is said again.
- **Background-work reminder:** said once per distinct set of background tasks in a session. A new task is said once, and the same tasks in another order are not new.

Blocking is unchanged. A stop that was refused is still refused, with its full reason, on every attempt; only advisory text is held back.

No configuration change is needed.
