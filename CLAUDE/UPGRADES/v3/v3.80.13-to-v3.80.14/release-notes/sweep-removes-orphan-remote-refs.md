# Callout: `branch-sweep` removes remote-tracking refs left by a removed remote (GitHub #1025)

**Plan**: none (GitHub #1025)
**Audience**: operators

A remote-tracking ref that no configured remote owns, such as one left behind when a remote was removed, had no route out. `branch-sweep --clean --remote` now removes it when the default branch's tracking ref holds its tip, and the local default branch too when there is one, by compare-and-swap on the tip it proved. A symbolic one is removed without touching its target, and any other is kept with its reason.
