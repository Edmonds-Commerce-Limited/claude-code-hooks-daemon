# Callout: the reasons for a branch removal are checked like any other text

**Plan**: 00665
**Audience**: projects that configure `sensitive_content`

**The reasons given to `branch-reject request` now meet the project's public patterns and secret word list** (issue #1152). A removal copies them into the tracked removal ledger. The daemon writes that file itself, so no check saw the text until the commit, when it was too late to reword it.

- A request whose reasons match a rule is refused before anything is stored. The refusal names the pattern, or the number of the word list entry, and never quotes the text.
- When a request was stored without this check, the removal still runs. The ledger line then holds a note with the cause in place of the reasons.
- When the project's rules cannot be read, the reasons count as unchecked and are handled the same way.

A review record written by a daemon with another record format is now refused with both format numbers (issue #895).
