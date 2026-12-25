# Callout: a tested exit status and restored text hide no error

**Plan**: 00672
**Audience**: everyone with `error_hiding_blocker` enabled

**`error_hiding_blocker` allows a silenced shell command whose exit status is tested** (issue #1076): `if cmd &>/dev/null; then`, the same with `while` and `until`, and `cmd &>/dev/null || exit 1`. Only the output is thrown away there. A silenced command whose status nobody reads is refused as before, and so is one followed by `|| true` or `|| :`.

**It also judges only what a write adds to the committed file.** A line that `HEAD` holds in the same place is restored or kept, so an Edit can put back a tracked line that would be refused as new. Before, an agent had no way back, because `git restore` and `git checkout -- <file>` are refused by their own guards. This holds for every language. One more copy of such a line is new, and a file git does not track is judged in full.
