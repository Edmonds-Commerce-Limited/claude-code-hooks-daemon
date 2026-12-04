# Callout: the status line shows when a compaction is due before the account usage limit

**Plan**: 00479
**Audience**: operators

- **What was wrong.** The daemon decided that a session should be compacted before the account's usage limit, but nothing on screen said so.
- **What changed.** The usage segment ends with `⏳ compact 7d 98%` while a compaction is due: the window that tripped it and its percentage, or `⏳ compact 5h ~12m` when the projected time to the limit tripped it. It uses the same decision as the context sidecar's `compact_before_limit` field, so it also shows where the sidecar handler is off. `status-line-explained` describes it.
- **Nothing to do.** No new option; `usage_compaction.enabled: false` hides the marker along with the decision.
