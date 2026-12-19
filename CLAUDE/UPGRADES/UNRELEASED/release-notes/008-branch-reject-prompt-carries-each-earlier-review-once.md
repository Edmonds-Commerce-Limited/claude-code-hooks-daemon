# Callout: the branch-reject defender prompt carries each earlier review once

**Plan**: 00667
**Audience**: operators

GitHub issue: #880.

When `branch-reject request` re-reviews work an earlier vote kept, the defender prompt now names each earlier keep review once, oldest first, by its review id, branch, tip and date. Each distinct reason is quoted once. A review whose reasons are all already quoted is listed by reference only, so a stack of branches no longer makes every later prompt repeat the whole history. The section is bounded at 4000 characters. The newest reviews take the budget first, one reason at a time, and a single long reason is clipped. Reasons past the bound are counted and their reviews named, and the defender is told they stand: "Doubt means keep: do not concede an item one of them may cover". An unquoted reason can therefore only push towards keeping the branch.

The dispatch gate still requires the printed prompt byte for byte. The prompt is shorter now, so it is easier to pass through exactly.
