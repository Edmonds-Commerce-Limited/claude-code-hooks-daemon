# Claude Code changelog review for v3.80.4

- FROM: 2.1.351 (v3.80.3's `reviewed_through`)
- TO: 2.1.351 (`claude --version` on the release host, 2026-12-17)

FROM and TO are the same version, so no Claude Code release falls in this
interval and there are no changes to classify. v3.80.3's review
(`261217-claude-code-review-v3.80.3.md`) covers 2.1.348 to 2.1.351, and its
adopt and conflict rows are ledger N993 and N994.

No instruction-loading change is in the interval, so the instruction contract
is not refreshed for this release.
