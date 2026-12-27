# Callout: An edit that only moves or removes lines of a script adds no read

**Plan**: 00672

**Audience**: everyone

`secret_file_guard` judges the text an Edit puts into a script and the script as it will be. An Edit that only moved a loop over a pattern such as `"$d"/.*tok` was refused, though the loop stood in the script already (GitHub #1203). It is now allowed when every line of the edited script was in it before, as often, and the script was refused for the same mention before the edit. An Edit with a new line beside such a loop is judged as before.

A pattern such as `"$d/a$n".*.tok` is now read as the one name it is, which begins with a letter and so reaches no hidden file; the same pattern without quotes was allowed already. `"$d/$n".*.tok` stays refused, because it reaches hidden files when `$n` is empty. Nothing to do.
