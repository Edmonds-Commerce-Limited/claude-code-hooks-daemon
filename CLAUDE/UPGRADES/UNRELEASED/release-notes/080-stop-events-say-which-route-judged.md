# Callout: `stop-events.jsonl` says which route judged a stop

**Plan**: none (GitHub #948)
**Audience**: operators

Some stops whose text began with `STOPPING BECAUSE:` have been denied as R-STOP-NO-REASON. The stop log could not say why, because it never recorded which of the stop guard's two sources it read: the Stop payload's `last_assistant_message`, or the transcript.

Each line of `untracked/stop-events.jsonl` now carries:

- `payload_present`: the payload carried a message;
- `client_version`: the Claude Code version found in the transcript's tail, or omitted when none was found;
- `route`: `payload` when that message was trusted, `transcript` when the transcript was read instead;
- `payload_prefix_line` and `payload_prefix_anywhere`, when there is a payload message: whether a line of it starts with the prefix (what the guard accepts), and whether the prefix appears anywhere (a bold or quoted prefix shows here only).

These are metadata only; the message text is never written. When a stop is denied unexpectedly, the line for that stop says which route judged it and what that route saw.
