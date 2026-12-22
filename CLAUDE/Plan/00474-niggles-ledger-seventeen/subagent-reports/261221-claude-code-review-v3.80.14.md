# Claude Code changelog review for v3.80.14

- FROM: 2.1.353 (v3.80.13's `reviewed_through`)
- TO: 2.1.353 (`claude --version` on the release host, 2026-12-21)

FROM and TO are the same version, so no Claude Code release falls in this
interval and there are no changelog entries to classify. v3.80.6's review
(`261219-claude-code-review-v3.80.6.md`) covers the interval up to 2.1.353.

The memory page recaptured by Step 1H changed its instruction-loading text in
two places:

- Under "Set up rules" it now states that a subdirectory's `.claude/rules/`
  files load on demand, like that subdirectory's CLAUDE.md.
- Under "Instructions seem lost after /compact" the sentence on what loads
  again on demand was reworded to include a subdirectory's `.claude/rules/`
  files.

The instructions contract was refreshed by HOOK-CONTRACT-REFRESH.md
"Refreshing the instruction-loading contract":

- new fact G3-12 anchors the first sentence;
- G5-02's statement and quote move to the reworded compaction sentence, since
  its old quote is no longer on the page;
- `META.json` moves to the new capture (`docs_sha256` 2656c997..., 55,810
  bytes).

Classification: no impact on the daemon. Its instruction-footprint model
(`docs_qa/footprint.py`) counts only the project root's `.claude/rules/` and
the user rules folder as launch-loaded, which is what the page now states.
