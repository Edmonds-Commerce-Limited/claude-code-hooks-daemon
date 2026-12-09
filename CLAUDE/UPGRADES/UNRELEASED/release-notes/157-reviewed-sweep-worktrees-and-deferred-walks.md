# Callout: a scratch walk that cannot finish an entry defers only that entry

**Plan**: 00474
**Audience**: operators

Addresses #608. The scratch classification walk shares one deadline and one inode cap across a scratch root. When
it ran out on one large entry, `hooks-daemon housekeeping --run scratch-sweep-apply` refused the whole run and
removed nothing, which on an over-cap tree happened every time. Now an entry whose walk did not finish (the walk
deadline, the inode cap, or an unreadable directory inside it) is KEPT for that run and listed as
`deferred: <path>`; every entry the walk did classify is swept as before. `hooks-daemon scratch-sweep request`
likewise drops a nominated entry whose walk did not finish, names it as deferred on stderr, and records the rest;
it refuses only when every nominated entry was deferred. An entry whose walk is incomplete is never archived.

Because an unfinished entry may hold a git pointer (`gitdir:`, `commondir` or `alternates`) into another entry,
every entry holding git data (a `.git`, `objects`, `HEAD`, `refs` and similar) is held as STUCK for that run.
A classification that could not read what every entry depends on (an unreadable pointer file, the process table, the
tracked files or the references) still refuses the whole run.
