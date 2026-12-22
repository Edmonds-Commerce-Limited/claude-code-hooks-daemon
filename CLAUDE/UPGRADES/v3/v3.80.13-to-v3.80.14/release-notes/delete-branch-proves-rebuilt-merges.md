# Callout: `delete-branch` proves a branch of rebuilt topic merges without running out of time (GitHub #806)

**Plan**: 00669
**Audience**: operators

A `ci/<topic>` branch whose only commits off the default branch are clean merges of parents the default already holds is now proved deletable directly, without the patch-equivalence search that ran out of its time budget on such branches (reported as issue #806; one batch had 13 of 15 branches refused this way). A merge that carries a change of its own is still refused.
