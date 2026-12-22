# Callout: `delete-branch` proves a chain of rebuilt merges, one level at a time (GitHub #1038)

**Plan**: 00669
**Audience**: operators

v3.80.14 proved a branch whose only commits are clean merges of parents the default branch holds (#806). A `ci/<topic>` branch built by merging topics one after another into the same line has merges whose parent is the merge before it, which the default does not hold, so such a branch still went to the patch-equivalence search and could run out of time. Now a merge's parent also counts when it is one of the branch's own merges already shown to be rebuilt. The proof runs bottom up, and every level must itself be a clean merge with nothing hand-made in it. A chain where any level carries a change of its own, or merges a topic the default lacks, is still refused.
