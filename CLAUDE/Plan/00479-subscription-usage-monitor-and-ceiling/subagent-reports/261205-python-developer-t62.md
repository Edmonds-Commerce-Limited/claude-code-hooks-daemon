# Task 6.2 report: the usage backstop and compaction pass-through

Commits: `882656a6a` (code and tests), `2cfbfce74` (docs, guidance, release note 180).

## Design

- `UsageBackstopConfig` (`config/models.py`), top-level `usage_backstop`: `enabled`, `threshold_percent`,
  `five_hour`, `seven_day`, default 95. Top level only (no per-host block): YAGNI, the owner asked for one number.
- `utils/usage_pause_gate.py`: `pause_breaches` and `fresh_pause_breaches` return the ceiling breaches, except while
  the owner's override is in force, when only windows at or above the backstop count (`UsageBreach.backstop`),
  host ceiling or none. `start_pause` refuses under an override only when a breach is not a backstop breach. The
  prompt gate, the tool gate and the stop gate all enter through `try_start_pause`, so all three enforce it.
  With no override the host's own ceiling decides (a host ceiling of 98 is deliberate and is kept).
- A held backstop pause is re-judged by the same functions, so a host with no ceiling does not lift it on the next
  prompt, and an early resume tick cannot lift it on a ceiling reading.

## Compaction

`is_compaction_prompt` (`utils/usage_pause_gate.py`) matches `/compact` as the first word. The prompt gate lets it
through before the hold and before pause entry (`handlers/user_prompt_submit/usage_pause_gate.py`, in `handle`).
It covers the pre-limit compaction and the supervisor's compact. PreToolUse and Stop are not involved in a
compaction, and no PreCompact handler reads the pause (pinned by a test).

## Resume tick under an override

The lift (`_lift`) now appends `override_notices`, and says "NOT confirmed" when ceiling breaches remain
(`current_breaches`), so the resume itself carries the Task 6.1 notice.

## Unreadable marker

Unchanged: still an override with no end. Under the backstop it does not suppress the pause (test:
`test_an_unreadable_marker_does_not_suppress_the_backstop`). Not changed because a fix needs a new policy for what
an unreadable marker means below the backstop, which is not small.

## Tests

New classes in `tests/unit/handlers/user_prompt_submit/test_usage_pause_gate.py` (backstop, hold, resume notice,
compaction), `tests/unit/config/test_usage_backstop_config.py`, and backstop cases in the tool gate, stop gate
and `utils` tests. Existing override tests used 95% under an override and now use 90%, since 95% is the backstop.
14 of the new gate tests failed before the fix.
