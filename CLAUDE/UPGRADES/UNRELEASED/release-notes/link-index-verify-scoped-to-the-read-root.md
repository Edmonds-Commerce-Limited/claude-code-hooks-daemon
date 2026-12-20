# Callout: a link-following read now verifies only the directories it can reach

**Plan**: 00652
**Audience**: operators

GitHub #1001. When a recursive read that follows symlinks (`grep -R`, `find -L`, `zip -r`, `cp -r`, `tar`) is judged against the protected files, the guard checks the project's link index. It used to prove every directory in the checkout on each such read, however small the directory being read. It now proves only the directories below the read root, and a command with several such reads proves each directory once, so a `src/` read costs `src/` instead of the whole checkout (about 1.4 ms instead of 314 ms on a 32,000-directory checkout). The answers are unchanged: each directory is still checked against the filesystem in the same call, nothing is cached across calls, and a read the guard cannot fully judge is denied as before. A read rooted at the project root still proves the whole project. A read root that turns out to be a link at check time is not trusted as empty: it stops, and the bounded fresh walk or a deny follows. Nothing to configure.
