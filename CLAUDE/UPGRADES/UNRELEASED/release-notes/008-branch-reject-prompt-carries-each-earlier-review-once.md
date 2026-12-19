# Callout: the branch-reject defender prompt carries each earlier review once

**Plan**: 00667
**Audience**: operators

GitHub issue: #880.

When `branch-reject request` re-reviews work an earlier vote kept, the defender prompt now names each earlier keep review once, oldest first, by its review id, branch, tip and date. Each distinct reason is quoted once. A review whose reasons are all already quoted is listed by reference only, so a stack of branches no longer makes every later prompt repeat the whole history. The section is bounded at 4000 characters. Reasons past the bound are counted, and the prompt points to their keep records rather than dropping them silently.

The dispatch gate still requires the printed prompt byte for byte. The prompt is shorter now, so it is easier to pass through exactly.
