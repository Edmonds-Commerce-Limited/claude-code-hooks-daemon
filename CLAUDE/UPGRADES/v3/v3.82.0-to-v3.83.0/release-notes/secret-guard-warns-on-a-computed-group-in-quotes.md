# Callout: The secret guard warns on a computed group in a quoted value

**Plan**: 00672
**Audience**: everyone

**A quoted regular expression such as `P="(x)?($y)"` is no longer refused as a protected path** (issue #1133). The part `?($y)` has the form of an extended glob, and the guard cannot know what `$y` holds, so it used to refuse. Bash expands no file pattern inside quotes, so the command is now allowed with a warning. It is still refused when the command shows a value that spells a protected name, when the letters around the group already fit one, when the variable is used without quotes later in the command, and when `eval` or a second shell reads the text again. An unquoted `cat ?($y)` is refused as before.
