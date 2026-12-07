# Callout: the daemon keeps a bounded history of usage readings

**Plan**: 00479
**Audience**: operators

- **What was wrong.** Only the latest usage reading was kept, so there was no record of how fast an account's windows rise.
- **What changed.** Each change of the 5-hour or weekly reading is appended as one JSON line to `untracked/usage-history.jsonl`, beside `usage-snapshot.json`. A line holds the observation time, the weekly window's reset time (`weekly_resets_at`, which tells accounts apart without naming them) and each window's percentage and reset time. It holds no account name, email or token. Unchanged readings and heartbeats append nothing, and the file keeps its newest 2,000 lines.
- **Nothing to do.** No option; a failure to write the history is logged and never affects the snapshot.
