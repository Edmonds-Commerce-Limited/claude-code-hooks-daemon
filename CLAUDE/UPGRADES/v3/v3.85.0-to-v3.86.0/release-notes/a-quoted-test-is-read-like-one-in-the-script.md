# Callout: A quoted test is read like one in the script

**Plan**: 00672

**Audience**: client projects

**A script that hands `'[[ $p == * ]]'` or a `case` item to another command, or keeps it in a variable, is no longer refused for the pattern in it.** The guard for protected files knew that such a pattern is compared with a string, but only where the test stood in the script itself. It now reads a quoted text that is one whole word in the same way. The same holds for `(( ))`.

Still judged as before:

- any other command in the same quoted text, such as `cat *` behind the test
- a value put together from several parts
- text on a line where `eval`, `ssh` or another shell joins it with other words
