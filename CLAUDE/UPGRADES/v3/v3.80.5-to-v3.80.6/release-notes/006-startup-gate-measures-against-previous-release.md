# Callout: the release start-up gate now compares against the previous release

**Plan**: none (GitHub #867)
**Audience**: operators

The release Step 8b start-up gate measures the candidate's daemon start CPU against the previous release's, in the same window and interleaved, and fails only when the candidate is slower by more than 0.05 s. The 2 s absolute budget is still reported, as a WARNING naming #867, but does not block until #867 lands (v3.80.7). The gate refuses to measure (exit 3, neither pass nor fail) when the host load per core is above 0.5; `--baseline-ref`, `--baseline-source` and `--max-load-per-core` override the defaults.
