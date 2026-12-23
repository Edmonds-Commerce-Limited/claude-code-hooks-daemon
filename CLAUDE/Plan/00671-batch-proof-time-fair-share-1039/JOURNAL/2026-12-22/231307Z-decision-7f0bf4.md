## 23:13 · decision · — — Task 2.7: cursor superseded by cap and CLI route

Task 2.7 changed design: the in-entry cursor is superseded by a per-entry cap plus routing to the CLI sweep.

- Proposed: an in-entry cursor so an entry larger than one slice is walked across runs (ENTRY-CURSOR.md, d072ee7a0), by coordinator ruling.
- Reviewed: the reviewer found the cursor safe, but doubted it reaches its goal. A proof that must fit one run's deadline rarely fits when the walk did not, and rebuilding the node list at proof time defeats the inode cap. Asked for a measurement first.
- Measured (STUCK-ENTRIES.md, ba7da4638), report-only. At the daemon budget, 14 entries are STUCK, all on the deadline and none large. The live session folder (about 103k nodes), walked first, consumed the shared deadline, so 13 of the 14 got no walk. At the CLI budget, all 584 entries across 66 roots were walked whole.
- Decided: route, not cursor. The reviewer ruled for a per-entry cap, not small-first ordering, which would need sizes before the walk and reorder the rotation. The coordinator confirmed, replacing the cursor ruling. ENTRY-CURSOR.md is kept, marked superseded.
- Built, red first each time: red 181c62015, then a3e212893, the cap SCRATCH_AUTO_APPLY_ENTRY_SHARE = 0.25 in the daemon auto-apply pass only, with every budget stop naming the CLI sweep. Red 3a81e52d6, then ebaf3d69f, the #608 deferral reason naming the CLI sweep. Red ae4c2847e, then 154f3cee3, the daemon pass naming each STUCK entry. 13e7bfece is the release-note callout; 529251bb7 ticks the task.
- Follow-up, not built: deciding a held session before its walk (STUCK-ENTRIES.md section (c)). It would not clear git-holding siblings, because a skipped walk is equally unwalked under #608.

Binding owner rule (2026-12-22 12:30Z), quoted: "if a large number of worktrees are being judged then the work should be batched and time limit should never be a concern". Consequence: a STUCK entry is reported by name, and the CLI sweep clears it. While the live session folder stays large, only the CLI sweep clears git-holding entries.
