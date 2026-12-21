# Callout: the link index is verified about 15% faster, with the same answers

**Plan**: 00652
**Audience**: client projects

For projects with many directories that run link-following reads or computed `cd` moves (Plan 00652 Task 2.8, candidate C9; GitHub #1001): the secret and quarantine guards check the project link index against the filesystem before each use: every directory is stat-ed and compared with the stored listing. On a large project that check is most of a link-following judgement (#1001 measured 1.5 to 4 s near the 200,000-directory cap). The check is now cheaper: each listing's shape is checked once, when it is made, instead of on every verify, and the per-directory loop does less work. On a 60,000-directory tree a whole verify fell from about 263 ms to about 218 ms (best of nine runs).

Nothing is skipped. Every directory is still stat-ed and compared on every use, so every verdict is the same. A test compares the index's answers with a fresh walk over random trees and changes, and gives the same result before and after.

A read rooted below the project root still pays for the whole project. Scoping that check to the read's own subtree (candidate C1 of the design) is planned for a later release.
