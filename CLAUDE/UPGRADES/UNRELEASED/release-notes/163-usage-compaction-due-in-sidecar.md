# Callout: the context sidecar records when a session should be compacted before the account usage limit

**Plan**: 00479
**Audience**: operators

- **What was wrong.** A session that reached the account's weekly limit with a large context stayed down and was expensive to resume, because a compaction is itself a model call and cannot run once the limit is reached. Only a ceiling configured under `hosts:` compacted, and only at its pause.
- **What changed.** The context sidecar (`context-sidecar/<session>.json`) gains a `compact_before_limit` field: `{window, used_percent, resets_at}` when the 5-hour window is at or above 80% or the weekly window at or above 90%, and the context holds at least 100,000 tokens, otherwise null. It is computed from the Status payload's own usage reading, so a missing, malformed or expired reading is never due. A window whose `hosts:` usage ceiling is at or below its threshold is left to the pause, which compacts at the pause.
- **Not yet acted on.** The daemon only records the decision. The supervisor does not read the field yet, so nothing is compacted until a later release teaches it to inject `/compact` at a safe point.
- **Config.** A new top-level `usage_compaction` block, on by default: `enabled`, per-window `five_hour` (default 80) and `seven_day` (default 90) thresholds, an optional `threshold_percent` for both, and `min_context_tokens`. The defaults differ because a small-allowance account's 5-hour window rose about 50 points per hour near the limit, so 90% left about 10 minutes for the turn in flight plus the compaction, while the weekly window rose at 1 point per hour or less. See the `config-changes` entry.
- **Nothing to do.** Set `usage_compaction.enabled: false` to switch it off.
