# Callout: A regular expression that begins with `.*` in a bash script names no file

**Plan**: 00672

**Audience**: everyone

Writing a bash script with `[[ $line =~ .*abc ]]` was refused by `secret_file_guard`, because `.*` read as a file pattern reaches any hidden file (GitHub #1202). An expression that begins with `.*` is now left alone inside `[[ ]]`, in a `case` arm, as the pattern of a `grep` in a function, and in a variable that the script uses only in such a test or arm. So is the pattern of a `grep` inside a quoted program that is one whole word, as in `on_host 'bootlist -v | grep -E ".*abc"'`, in a script and in a Bash command. The same text given to a command that opens files is refused as before, and so is one handed to a function of the script as an argument. Nothing to do.
