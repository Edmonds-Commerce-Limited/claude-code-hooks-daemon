# Callout: every quarantine guard deny names its cause in the verdict log (GitHub #1037)

**Plan**: none (observability)
**Audience**: operators reading `verdicts.jsonl`

`quarantine_artefact_read_guard` used to record a cause on only one of its deny routes, a command word it could not place. A deny from any other route had a null `cause`, so a deny that nobody saw in the transcript could not be explained afterwards. Every deny of this guard now carries one fixed label:

| `cause`                     | Meaning                                                                   |
| --------------------------- | ------------------------------------------------------------------------- |
| `artefact-reached`          | judged: the call reads a quarantined artefact (a literal path or a reach) |
| `word-placement-unresolved` | a word of the command could not be placed, so the guard failed closed     |
| `link-walk-failed-closed`   | a link-following read stopped for a reason other than time or size        |
| `give-up-unclassified`      | a give-up route the guard does not classify yet                           |

A scan stopped on its time or size limit (#994) is still an advisory allow, never a deny, so a `deadline` label never appears on a deny line. As before, the line carries no command text. The issue also asked for the position of the word on a placement failure. That is not recorded yet: the verdict line has no position field.
