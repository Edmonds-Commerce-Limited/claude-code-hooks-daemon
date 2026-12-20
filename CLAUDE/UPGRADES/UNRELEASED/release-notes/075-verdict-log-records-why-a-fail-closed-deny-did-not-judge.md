# Callout: `verdicts.jsonl` records why a fail-closed deny did not judge the call

**Plan**: none (GitHub #999)
**Audience**: operators

For agents and operators reading a deny they cannot explain: a guard that denies without judging the call on its merits now says why in the verdict log. Two cases need this: the guard gave up, or the chain denied in its place. Every line of `verdicts.jsonl` carries two new fields, both null on an ordinary verdict:

- `cause`: one fixed label, never free text. The labels are `handler-exception`, `not-judged-in-time`, `input-too-large`, `input-size-unmeasured` and `word-placement-unresolved`.
- `exc`: the exception's class name, never its message.

A safety guard that raises is now recorded as a deny with cause `handler-exception`; before, the chain denied in its place and recorded nothing. A raise the chain lets through is still not recorded.

Two denies the chain makes before any guard judges the call now get a line too. Each is recorded under the handler name `chain`, so no guard is charged with a deny it never made:

- the dispatch never returned, or had no room to start (`not-judged-in-time`);
- the input's size could not be measured against the safety limit (`input-size-unmeasured`). `flaggable_content_channel_guard` and `quarantine_artefact_read_guard` record `word-placement-unresolved` when they deny a command whose words they could not place.

The log stays metadata only, so a seat whose daemon CLI is refused can read a deny's cause with a plain file read.

The daemon writes no log file. The docs no longer point at `daemon-<host>.log`, and the unused helper that computed that path has been removed, along with the `CLAUDE_HOOKS_LOG_PATH` variable, which nothing read. Read live logs with `hooks-daemon logs`.
