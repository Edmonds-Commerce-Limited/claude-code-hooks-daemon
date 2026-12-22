# Callout: every quarantine guard give-up deny names its cause in the verdict log (GitHub #1037)

**Plan**: none (GitHub #1037)
**Audience**: operators

`quarantine_artefact_read_guard` used to record a cause on only one of its give-up routes, a command word it could not place. A link walk that failed closed logged a null `cause`, which reads the same as a real reach, so such a deny could not be explained afterwards. Every give-up route now carries its cause:

| `cause`                     | Meaning                                                               |
| --------------------------- | --------------------------------------------------------------------- |
| `word-placement-unresolved` | a word of the command could not be placed, so the guard failed closed |
| `link-walk-failed-closed`   | a link-following read stopped for a reason other than time or size    |
| `give-up-unclassified`      | a give-up route that sets no cause of its own (a newer route)         |

For every guard, a deny with a null `cause` was judged on its merits and found. For this guard, that means the call really reaches a quarantined artefact. A scan stopped on its time or size limit (#994) is still an advisory allow, never a deny. As before, the line carries no command text. The issue also asked for the position of the word on a placement failure. That is not recorded yet: the verdict line has no field for it.
