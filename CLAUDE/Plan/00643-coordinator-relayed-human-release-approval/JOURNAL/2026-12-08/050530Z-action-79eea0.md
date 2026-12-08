## 05:05 · action · — — Issue 479 fix merged

Merged PR #482 (merge commit e18f679e5). It fixes #479: unbounded recursion in the secret guard's span resolver on deeply nested `${`/`$(` spans.

- `shell_expansion` bounds span nesting at 64. Past that bound it raises a distinct `SpanNestingTooDeepError`, and `secret_file_guard` maps that error to its unresolved finding (DENY).
- The first attempt raised `UnresolvableBraceQuotingError` instead. Its give-up path does only a literal check, so a brace-spelled protected name read after a span 65 to about 300 levels deep was allowed. An Opus security review caught this and the fix was reworked.
- The re-review approved the final fix: D=65 and D=100 are denied, shallow commands behave as on main, and there is no slowdown on large inputs. Targeted tests: 465 passed.
- Two non-blocking follow-ups were added to #484: the quarantine read guard's fallback, and a fail-closed false positive on pathological Write/Edit content. The pre-existing gap of `$(` nested five or more deep before a braced name also stays open on #484.
- Post-merge: fast-forwarded main and restarted the daemon (RUNNING); sweep 72 ran in the background.
