# Claude Code changelog review for v3.80.12

- FROM: 2.1.353 (v3.80.11's `reviewed_through`)
- TO: 2.1.353 (`claude --version` on the release host, 2026-12-20)

FROM and TO are the same version, so no Claude Code release falls in this
interval and there are no changes to classify. v3.80.6's review
(`261219-claude-code-review-v3.80.6.md`) covers the interval up to 2.1.353.

No instruction-loading change is in the interval, so the instruction contract
is not refreshed for this release. The memory page recaptured by Step 1H still
matches the contract's recorded hash (`tests/unit/docs_qa/test_instructions_contract.py`
passes on the refreshed tree).
