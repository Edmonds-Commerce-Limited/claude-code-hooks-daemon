# Claude Code changelog review for v3.80.13

- FROM: 2.1.353 (v3.80.12's `reviewed_through`)
- TO: 2.1.353 (`claude --version` on the release host, 2026-12-21)

FROM and TO are the same version, so no Claude Code release falls in this
interval and there are no changelog entries to classify. v3.80.6's review
(`261219-claude-code-review-v3.80.6.md`) covers the interval up to 2.1.353.

The memory page recaptured by Step 1H did change, in its instruction-loading
text: under "Path-specific rules" it now states that a path-scoped rule does
not load when Claude changes a matching file with a shell command such as
`sed -i`, and that instructions which must cover such changes belong in a rule
that loads at session start. The instructions contract was refreshed by
HOOK-CONTRACT-REFRESH.md "Refreshing the instruction-loading contract": new
fact G3-11 anchors that sentence, and `META.json` moves to the new capture
(`docs_sha256` 03c3e8f5..., 55,739 bytes). No existing fact's quote changed.

Classification: no impact on the daemon. It already treats a Bash-authored
file as unseen by Write/Edit-keyed guards (the CLAUDE.md block says so), and
none of its handlers relies on a path-scoped rule loading for a shell edit.
