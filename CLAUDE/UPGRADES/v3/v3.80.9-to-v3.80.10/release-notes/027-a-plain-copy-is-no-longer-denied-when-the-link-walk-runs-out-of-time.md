# Callout: a plain copy is no longer denied when the link walk runs out of time

**Plan**: none (GitHub #952)
**Audience**: operators

`cp <one file> <destination>` was sometimes refused as R-SECRET-READ ("This recursive search would read a protected file under its roots", entry 1). The copy is a read that follows links. With the project's link index not yet built, the guard walked the source file for links and checked its deadline before noticing the root was a file. A slow evaluation then answered with the first protected pattern, although nothing matched.

- **A file is never walked for links.** A read rooted at a regular file, a missing path or a link to a file holds no link below it, so it is judged by that file alone.
- **A walk that runs out of time or hits its directory cap warns, it does not deny.** The secret guard warns and never fails closed on what it could not judge. Such a read is allowed with an advisory saying the walk stopped and why. A protected file found before the walk stopped is still refused, and so is one directly under the read's root.
