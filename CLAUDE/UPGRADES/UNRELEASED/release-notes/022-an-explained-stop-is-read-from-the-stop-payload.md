# Callout: an explained stop is read from the Stop payload, so a late transcript line no longer denies it

**Plan**: none (GitHub #948)
**Audience**: operators

`auto_continue_stop` looked for the `STOPPING BECAUSE:` prefix only in the transcript, re-reading it for about 3 seconds. Claude Code now writes the final assistant line 4 to 5 seconds after the Stop hook fires, so a correctly explained stop was denied with R-STOP-NO-REASON, costing a turn each time.

- **The payload is read first.** The Stop payload's `last_assistant_message` is the current turn's text. When it is present and not empty, it alone decides: with the prefix the stop is allowed, without it the stop is denied, even if an earlier explained line sits at the transcript's end. The rhetorical-question hard block and the awaiting-human marker read the same text.
- **The transcript is the fallback.** A payload with no message (an older Claude Code) is judged from the transcript exactly as before, poll included.
