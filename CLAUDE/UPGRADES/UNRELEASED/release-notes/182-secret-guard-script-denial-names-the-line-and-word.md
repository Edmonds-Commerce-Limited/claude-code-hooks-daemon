# Callout: a script `secret_file_guard` cannot place is denied with the line and word named

**Plan**: 00474
**Audience**: operators

- **What was wrong.** A `Write` of a script that moved to a directory computed when it runs (`cd "$R"`, `tar -cf - -C "${R}" evidence`) was denied by `secret_file_guard` (R-SECRET-SCRIPT-AUTHOR) while the project's link scan was unfinished, and the denial named a word such as the `#!` line that was not the cause.
- **What changed.** The denial now names the computed directory change and its line, then the first word after it the guard could not place, with its line and column. It never names the `#!` line or the pieces of the operand. It also says why the script is denied: the content of a script is not judged again when it is run. Every verdict is unchanged. Every word or line a `secret_file_guard` denial quotes first passes the secret word list redactor, so a quoted word never carries a secret-list term (one line, at most 80 characters).
- **Action.** Write the script with literal directories, or run the commands directly, where the `Bash` route can judge them.
