# SSOT Rule for docs/

**Single Source of Truth**: the documentation-SSoT rules live in [CLAUDE/DocumentationStrategy.md](../CLAUDE/DocumentationStrategy.md); the table below routes each human-docs topic to its canonical file.

| Topic                                  | Canonical Source                        |
| -------------------------------------- | --------------------------------------- |
| Per-handler options, values, defaults  | `docs/guides/HANDLER_REFERENCE.md`      |
| Configuration format & structure       | `docs/guides/CONFIGURATION.md`          |
| Installation & first-use               | `docs/guides/GETTING_STARTED.md`        |
| Keeping installs current, going back   | `docs/guides/KEEPING_UP_TO_DATE.md`     |
| Troubleshooting                        | `docs/guides/TROUBLESHOOTING.md`        |
| QA suite (human overview)              | `docs/QA.md`                            |
| Plan system (human overview)           | `docs/PLAN_SYSTEM.md`                   |
| Vendoring remote docs (human guide)    | `docs/guides/REMOTE_DOCS.md`            |
| Claude Code plugins beside the daemon  | `docs/guides/CLAUDE_CODE_PLUGINS.md`    |
| Subagent model tiers (human guide)     | `docs/guides/SUBAGENT_MODEL_TIERS.md`   |
| Session-state JSON contract, schemas   | `docs/guides/SESSION_STATE_CONTRACT.md` |
| "Fully wired" client checklist, proofs | `docs/guides/FULLY_WIRED_CHECKLIST.md`  |
| Logo, palette, brand usage rules       | `docs/brand/README.md`                  |

**When adding new content**: put it in the canonical file and add a link from any other file that needs to mention it. Do not copy-paste the content.
